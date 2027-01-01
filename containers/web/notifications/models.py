from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from core.models import BaseModel
from core.permissions import BOARDS_VIEW
from tenancy.access import TenantModel, TenantQuerySet


class Kind(models.TextChoices):
    ASSIGNED = 'assigned', _('Assigned to me')
    MENTION = 'mention', _('Mentions')
    COMMENT = 'comment', _('Comments on my cards')
    DUE = 'due', _('Due dates of my cards')
    CHANGE = 'change', _('Other changes to my cards')


def get_all_kinds():
    return list(Kind.values)


def get_important_kinds():
    return [kind for kind in Kind.values if kind != Kind.CHANGE]


class NotificationQuerySet(TenantQuerySet):
    def accessible_by(self, user):
        """Only the ones of the user, and only while the user can see the card."""
        cards = self.model._meta.get_field('card').related_model.objects.accessible_by(user)
        return self.filter(user=user, card__in=cards)

    def editable_by(self, user):
        return self.accessible_by(user)


class Notification(TenantModel):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='notifications')
    card = models.ForeignKey('boards.Card', on_delete=models.CASCADE, related_name='+')
    kind = models.CharField(max_length=10, choices=Kind)
    # The most recent change. Empty for due dates.
    entry = models.ForeignKey('activity.ActivityEntry', on_delete=models.CASCADE, null=True, related_name='+')
    # Changes of the same person in the same card, in sequence, share one notification.
    total = models.PositiveIntegerField(default=1)
    due_date = models.DateField(null=True)
    read_at = models.DateTimeField(null=True)
    emailed_at = models.DateTimeField(null=True)

    view_permission = BOARDS_VIEW
    manage_permission = BOARDS_VIEW
    organization_path = 'card__column__board__organization'
    board_path = 'card__column__board'

    objects = NotificationQuerySet.as_manager()

    class Meta:
        verbose_name = _('notification')
        ordering = ['-updated']
        indexes = [models.Index(fields=['user', '-updated'])]
        constraints = [models.UniqueConstraint(
            fields=['user', 'card', 'due_date'], name='unique_due_notification', condition=models.Q(kind='due'))]

    def __str__(self):
        return f'{self.get_kind_display()}: {self.card}'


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


class MutedBoard(BaseModel):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='muted_boards')
    board = models.ForeignKey('boards.Board', on_delete=models.CASCADE, related_name='muted_by')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'board'], name='unique_muted_board')]

    def __str__(self):
        return f'{self.user}: {self.board}'
