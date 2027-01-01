import zoneinfo

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from boards.models import Board, BoardItem, Card
from core.models import BaseModel
from core.permissions import AUTOMATIONS_MANAGE


class Automation(BoardItem):
    """Changes that a board makes by itself. The options are defined in catalog.py and stored by their names."""

    class Type(models.TextChoices):
        RULE = 'rule', _('Rule')
        SCHEDULE = 'schedule', _('Scheduled')
        DUE = 'due', _('Due date')
        CARD_BUTTON = 'card_button', _('Card button')
        BOARD_BUTTON = 'board_button', _('Board button')

    board = models.ForeignKey(Board, on_delete=models.CASCADE, related_name='automations')
    name = models.CharField(_('name'), max_length=100)
    type = models.CharField(_('type'), max_length=12, choices=Type)
    trigger = models.JSONField(default=dict, blank=True)
    conditions = models.JSONField(default=dict, blank=True)
    actions = models.JSONField(default=list)
    is_enabled = models.BooleanField(_('enabled'), default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    # Of the person who created it. Dates, times and variables use them.
    timezone = models.CharField(max_length=64, blank=True)
    language = models.CharField(max_length=10, blank=True)
    # Only for scheduled automations.
    next_run_at = models.DateTimeField(null=True, blank=True)
    # Due dates before this moment do not start the automation.
    active_since = models.DateTimeField()
    failures = models.PositiveIntegerField(default=0)

    manage_permission = AUTOMATIONS_MANAGE
    organization_path = 'board__organization'
    board_path = 'board'

    class Meta:
        verbose_name = _('automation')
        ordering = ['created']

    def __str__(self):
        return self.name

    @property
    def zone(self):
        return zoneinfo.ZoneInfo(self.timezone or settings.TIME_ZONE)


class AutomationRun(BaseModel):
    """The result of each execution. Only the most recent ones are kept."""

    class Status(models.TextChoices):
        COMPLETED = 'completed', _('Completed')
        SKIPPED = 'skipped', _('No matching cards')
        FAILED = 'failed', _('Failed')

    automation = models.ForeignKey(Automation, on_delete=models.CASCADE, related_name='runs')
    status = models.CharField(max_length=10, choices=Status)
    started_by_name = models.CharField(max_length=150, blank=True)
    card_name = models.CharField(max_length=250, blank=True)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ['-created']

    def __str__(self):
        return f'{self.automation}: {self.status}'


class DueRun(BaseModel):
    """Each automation runs once for each due date of a card."""

    automation = models.ForeignKey(Automation, on_delete=models.CASCADE, related_name='due_runs')
    card = models.ForeignKey(Card, on_delete=models.CASCADE, related_name='+')
    due_date = models.DateField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['automation', 'card', 'due_date'], name='unique_due_run')]

    def __str__(self):
        return f'{self.automation}: {self.card}'
