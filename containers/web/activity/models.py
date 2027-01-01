from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from core.actor import ORIGIN_API, ORIGIN_AUTOMATIC, ORIGIN_COMMAND, ORIGIN_INTERFACE
from core.permissions import ACTIVITY_VIEW
from tenancy.access import TenantModel


class ActivityEntry(TenantModel):
    """One change made by a person, an assistant or the system. Entries are never edited or deleted."""

    class Origin(models.TextChoices):
        INTERFACE = ORIGIN_INTERFACE, _('Interface')
        API = ORIGIN_API, _('API')
        AUTOMATIC = ORIGIN_AUTOMATIC, _('Automatic')
        COMMAND = ORIGIN_COMMAND, _('Server command')

    # Empty only for sign-in attempts with a username that does not exist.
    tenant = models.ForeignKey(
        'tenancy.Tenant', on_delete=models.CASCADE, null=True, editable=False, related_name='+')
    organization = models.ForeignKey(
        'tenancy.Organization', on_delete=models.SET_NULL, null=True, related_name='+')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    user_name = models.CharField(max_length=150)
    # Only for changes made by an automation.
    started_by_name = models.CharField(max_length=150, blank=True)
    user_is_assistant = models.BooleanField(default=False)
    origin = models.CharField(max_length=10, choices=Origin)
    api_key_name = models.CharField(max_length=100, blank=True)
    ip_address = models.GenericIPAddressField(null=True)
    action = models.CharField(max_length=30)
    permission = models.CharField(max_length=50, blank=True)
    object_type = models.CharField(max_length=30)
    object_uuid = models.UUIDField(null=True, db_index=True)
    object_name = models.CharField(max_length=250, blank=True)
    parent_type = models.CharField(max_length=30, blank=True)
    parent_uuid = models.UUIDField(null=True, db_index=True)
    parent_name = models.CharField(max_length=250, blank=True)
    board_uuid = models.UUIDField(null=True, db_index=True)
    board_name = models.CharField(max_length=100, blank=True)
    changes = models.JSONField(default=list)

    view_permission = ACTIVITY_VIEW
    manage_permission = ACTIVITY_VIEW

    class Meta:
        verbose_name = _('activity entry')
        ordering = ['-created', '-pk']
        indexes = [models.Index(fields=['tenant', '-created'])]

    @property
    def card_uuid(self):
        """The card that was changed, or that contains what was changed."""
        if self.object_type == 'card':
            return self.object_uuid
        return self.parent_uuid if self.parent_type == 'card' else None

    @property
    def assistant_uuid(self):
        """The assistant that was changed, or that owns the API key."""
        if self.object_type == 'assistant':
            return self.object_uuid
        return self.parent_uuid if self.parent_type == 'assistant' else None

    def __str__(self):
        return f'{self.user_name}: {self.action} {self.object_type}'
