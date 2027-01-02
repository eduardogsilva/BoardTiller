from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from core.models import BaseModel
from core.permissions import BOARDS_VIEW
from tenancy.access import TenantModel, TenantQuerySet


class Kind(models.TextChoices):
    ASSIGNED = 'assigned', _('Assigned to me')
    MENTION = 'mention', _('Mentions')
    DECISION = 'decision', _('Decision requests')
    COMMENT = 'comment', _('Comments on my cards')
    DUE = 'due', _('Due dates of my cards')
    CHANGE = 'change', _('Other changes to my cards')
    AUTOMATION = 'automation', _('Messages from automations')
    INTEGRATION = 'integration', _('Integrations of my boards')


def get_all_kinds():
    return list(Kind.values)


def get_important_kinds():
    return [kind for kind in Kind.values if kind != Kind.CHANGE]


class NotificationQuerySet(TenantQuerySet):
    def accessible_by(self, user):
        """Only the ones of the user, and only while the user can see the board."""
        return super().accessible_by(user).filter(user=user)

    def editable_by(self, user):
        return self.accessible_by(user)


class Notification(TenantModel):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='notifications')
    board = models.ForeignKey('boards.Board', on_delete=models.CASCADE, related_name='+')
    # Empty for messages about the board.
    card = models.ForeignKey('boards.Card', on_delete=models.CASCADE, null=True, related_name='+')
    kind = models.CharField(max_length=20, choices=Kind)
    # Only for the warnings about an integration.
    integration = models.ForeignKey(
        'integrations.Integration', on_delete=models.CASCADE, null=True, related_name='+')
    # The text of an automation, or the code of the warning about an integration.
    message = models.TextField(blank=True)
    # The most recent change. Empty for due dates and automations.
    entry = models.ForeignKey('activity.ActivityEntry', on_delete=models.CASCADE, null=True, related_name='+')
    # Changes of the same person in the same card, in sequence, share one notification.
    total = models.PositiveIntegerField(default=1)
    due_date = models.DateField(null=True)
    read_at = models.DateTimeField(null=True)
    emailed_at = models.DateTimeField(null=True)

    view_permission = BOARDS_VIEW
    manage_permission = BOARDS_VIEW
    organization_path = 'board__organization'
    board_path = 'board'

    objects = NotificationQuerySet.as_manager()

    class Meta:
        verbose_name = _('notification')
        ordering = ['-updated']
        indexes = [models.Index(fields=['user', '-updated'])]
        constraints = [models.UniqueConstraint(
            fields=['user', 'card', 'due_date'], name='unique_due_notification', condition=models.Q(kind='due'))]

    def __str__(self):
        return f'{self.get_kind_display()}: {self.card or self.board}'

    def get_absolute_url(self):
        if self.integration:
            return reverse('integration_detail', args=[self.integration.uuid])
        if self.card:
            return reverse('card_detail', args=[self.card.uuid])
        return reverse('automation_list', args=[self.board.uuid])


class NotificationSettings(BaseModel):
    """Which notifications a person receives in each place. Without this record, the default values apply."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='notification_settings')
    bell = models.JSONField(default=get_all_kinds)
    browser = models.JSONField(default=get_important_kinds)
    email = models.JSONField(default=get_important_kinds)
    emails_enabled = models.BooleanField(default=True)

    def __str__(self):
        return str(self.user)


class PushDevice(BaseModel):
    """A browser that receives notifications while the application is closed. It is deleted with the session."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='push_devices')
    session = models.OneToOneField('sessions.Session', on_delete=models.CASCADE, related_name='push_device')
    # Private: whoever has the address and the keys can send messages to the device.
    endpoint = models.CharField(max_length=1000, unique=True)
    public_key = models.CharField(max_length=100)
    auth_secret = models.CharField(max_length=50)
    browser = models.CharField(max_length=100, blank=True)
    # For a person who has not chosen a language, the one of the browser.
    language = models.CharField(max_length=10, blank=True)
    delivered_at = models.DateTimeField(null=True)
    # Kept until the session ends, so that the browser does not register itself again.
    removed_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ['-created']

    def __str__(self):
        return self.browser


class MutedBoard(BaseModel):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='muted_boards')
    board = models.ForeignKey('boards.Board', on_delete=models.CASCADE, related_name='muted_by')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'board'], name='unique_muted_board')]

    def __str__(self):
        return f'{self.user}: {self.board}'
