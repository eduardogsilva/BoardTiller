from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _

from core.permissions import INTEGRATIONS_MANAGE
from integrations.catalog import (
    COLUMN_REQUIREMENTS, IDENTITY, BoardPermission, ColumnAction, WebhookEvent,
)
from tenancy.access import TenantModel


class Integration(TenantModel):
    """A form, script or system that is a member of one board and works through the API with its own key."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='integration')
    board = models.ForeignKey('boards.Board', on_delete=models.CASCADE, related_name='integrations')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    description = models.CharField(_('description'), max_length=200, blank=True)
    # Codes of BoardPermission.
    permissions = models.JSONField(_('board permissions'), default=list, blank=True)
    # Addresses or networks. Empty accepts any address.
    allowed_addresses = models.JSONField(_('allowed IP addresses'), default=list, blank=True)
    expires_at = models.DateField(_('expiration date'), null=True, blank=True)

    # The beginning of the key, to recognize it.
    prefix = models.CharField(max_length=12)
    key_hash = models.CharField(max_length=64, unique=True)
    key_created_at = models.DateTimeField(default=timezone.now)
    revoked_at = models.DateTimeField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    last_address = models.GenericIPAddressField(null=True, blank=True)
    # Networks that already used the key, to notice a new one.
    known_networks = models.JSONField(default=list, blank=True)
    # The last time the limit of requests was reached.
    limited_at = models.DateTimeField(null=True, blank=True)

    webhook_url = models.URLField(_('webhook address'), max_length=500, blank=True)
    # Codes of WebhookEvent.
    webhook_events = models.JSONField(_('webhook events'), default=list, blank=True)
    # Readable, because it is needed to sign each delivery.
    webhook_secret = models.CharField(max_length=100, blank=True)

    view_permission = INTEGRATIONS_MANAGE
    manage_permission = INTEGRATIONS_MANAGE
    organization_path = 'board__organization'
    board_path = 'board'
    activity_secret_fields = ('key_hash', 'webhook_secret')

    class Meta:
        verbose_name = _('integration')
        ordering = ['created']

    def __str__(self):
        return str(self.user)

    @property
    def is_expired(self):
        return self.expires_at is not None and self.expires_at < timezone.localdate()

    @property
    def is_active(self):
        return self.revoked_at is None and not self.is_expired and self.user.is_active

    @cached_property
    def grants(self):
        """The actions by the primary key of the column. Only for use inside the server."""
        return {grant.column_id: set(grant.actions) for grant in self.column_grants.all()}

    def get_columns(self, action=None):
        """The primary keys of the columns with the action, or with any of them."""
        return [column for column, actions in self.grants.items() if action is None and actions or action in actions]

    def allows(self, action):
        """Whether the permissions include the action in at least one place."""
        if action == IDENTITY:
            return True
        if action in BoardPermission.values and action not in self.permissions:
            return False
        required = COLUMN_REQUIREMENTS.get(action)
        return required is None or bool(self.get_columns(required))

    def allows_in(self, action, column_id):
        required = COLUMN_REQUIREMENTS.get(action)
        return required is not None and self.allows(action) and required in self.grants.get(column_id, ())


class ColumnGrant(TenantModel):
    """What an integration can do with the cards of one column."""

    integration = models.ForeignKey(Integration, on_delete=models.CASCADE, related_name='column_grants')
    column = models.ForeignKey('boards.Column', on_delete=models.CASCADE, related_name='+')
    # Codes of ColumnAction.
    actions = models.JSONField(default=list)

    view_permission = INTEGRATIONS_MANAGE
    manage_permission = INTEGRATIONS_MANAGE
    organization_path = 'integration__board__organization'
    board_path = 'integration__board'

    class Meta:
        ordering = ['column__position', 'created']
        constraints = [models.UniqueConstraint(fields=['integration', 'column'], name='unique_column_grant')]

    def __str__(self):
        return f'{self.column}: {self.action_labels}'

    @property
    def action_labels(self):
        return ', '.join(str(label) for value, label in ColumnAction.choices if value in self.actions)

    def clean(self):
        if self.column.board != self.integration.board:
            raise ValidationError(_('Select a column of this board.'))


class IntegrationRequest(TenantModel):
    """A request made with the key, including the refused ones. Kept for some days."""

    integration = models.ForeignKey(Integration, on_delete=models.CASCADE, related_name='requests')
    method = models.CharField(max_length=10)
    path = models.CharField(max_length=300)
    status = models.PositiveSmallIntegerField()
    ip_address = models.GenericIPAddressField(null=True)

    view_permission = INTEGRATIONS_MANAGE
    manage_permission = INTEGRATIONS_MANAGE
    organization_path = 'integration__board__organization'
    board_path = 'integration__board'

    class Meta:
        ordering = ['-created', '-pk']
        indexes = [models.Index(fields=['integration', '-created'])]

    def __str__(self):
        return f'{self.method} {self.path}: {self.status}'

    @property
    def was_refused(self):
        return self.status in (401, 403, 404)


class WebhookDelivery(TenantModel):
    """An event sent to the address of an integration."""

    class Status(models.TextChoices):
        PENDING = 'pending', _('Pending')
        DELIVERED = 'delivered', _('Delivered')
        FAILED = 'failed', _('Failed')

    integration = models.ForeignKey(Integration, on_delete=models.CASCADE, related_name='deliveries')
    event = models.CharField(max_length=20)
    # Empty for tests.
    card = models.ForeignKey('boards.Card', on_delete=models.CASCADE, null=True, related_name='+')
    content = models.JSONField()
    status = models.CharField(max_length=10, choices=Status, default=Status.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, db_index=True)
    response_status = models.PositiveSmallIntegerField(null=True)
    error = models.CharField(max_length=200, blank=True)

    view_permission = INTEGRATIONS_MANAGE
    manage_permission = INTEGRATIONS_MANAGE
    organization_path = 'integration__board__organization'
    board_path = 'integration__board'

    class Meta:
        ordering = ['-created', '-pk']
        indexes = [models.Index(fields=['integration', '-created'])]

    def __str__(self):
        return f'{self.event}: {self.status}'

    @property
    def event_label(self):
        return dict(WebhookEvent.choices).get(self.event, _('Test'))
