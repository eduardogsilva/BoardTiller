from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator, MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.functions import Lower
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from core.colors import COLOR_CHOICES, DEFAULT_COLOR
from core.models import BaseModel
from core.permissions import (
    BOARDS_MANAGE, BOARDS_VIEW, CARDS_MANAGE, COLUMNS_MANAGE, COMMENTS_MANAGE, EPICS_MANAGE, LABELS_MANAGE,
    SPRINTS_MANAGE,
)
from tenancy.access import TenantModel

DUE_SOON_DAYS = 2


class Board(TenantModel):
    class Mode(models.TextChoices):
        KANBAN = 'kanban', _('Kanban')
        SCRUM = 'scrum', _('Scrum')

    organization = models.ForeignKey(
        'tenancy.Organization', on_delete=models.CASCADE, related_name='boards', verbose_name=_('organization'))
    name = models.CharField(_('name'), max_length=100)
    description = models.TextField(
        _('description'), max_length=2000, validators=[MaxLengthValidator(2000)], blank=True)
    # Every assistant that reads the board receives them.
    assistant_instructions = models.TextField(
        _('instructions for AI assistants'), max_length=5000, validators=[MaxLengthValidator(5000)], blank=True)
    color = models.CharField(_('color'), max_length=10, choices=COLOR_CHOICES, default=DEFAULT_COLOR)
    # How translucent the columns and cards are, from 0 to 100.
    glass = models.PositiveSmallIntegerField(_('glass effect'), default=50, validators=[MaxValueValidator(100)])
    mode = models.CharField(_('mode'), max_length=10, choices=Mode, default=Mode.KANBAN)
    shows_column_age = models.BooleanField(_('time in column'), default=False)

    view_permission = BOARDS_VIEW
    manage_permission = BOARDS_MANAGE
    board_path = 'pk'

    class Meta:
        verbose_name = _('board')
        ordering = ['name', 'created']

    def __str__(self):
        return self.name


    @property
    def is_scrum(self):
        return self.mode == self.Mode.SCRUM


class BoardPreference(BaseModel):
    """How each person displays a board."""

    class View(models.TextChoices):
        BOARD = 'board', _('Board')
        LIST = 'list', _('List')
        CALENDAR = 'calendar', _('Calendar')
        TIMELINE = 'timeline', _('Timeline')

    class Group(models.TextChoices):
        NONE = '', _('None')
        ASSIGNEE = 'assignee', _('Assignee')
        LABEL = 'label', _('Label')
        EPIC = 'epic', _('Epic')

    class TimelineTitles(models.TextChoices):
        BARS = 'bars', _('Titles on bars')
        COLUMN = 'column', _('Title column')

    class TimelinePeriod(models.TextChoices):
        FOUR_WEEKS = '4w', _('4 weeks')
        EIGHT_WEEKS = '8w', _('8 weeks')
        SIX_MONTHS = '6m', _('6 months')
        ONE_YEAR = '1y', _('1 year')

    TIMELINE_BEFORE_CHOICES = [(percentage, f'{percentage}%') for percentage in range(0, 101, 10)]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='board_preferences')
    board = models.ForeignKey(Board, on_delete=models.CASCADE, related_name='preferences')
    is_favorite = models.BooleanField(default=False)
    opened_at = models.DateTimeField(null=True, blank=True)
    view = models.CharField(max_length=10, choices=View, default=View.BOARD)
    group = models.CharField(max_length=10, choices=Group, blank=True)
    # Empty until the person chooses: the title column on phones and the bars on computers.
    timeline_titles = models.CharField(max_length=10, choices=TimelineTitles, blank=True)
    timeline_period = models.CharField(max_length=2, choices=TimelinePeriod, default=TimelinePeriod.EIGHT_WEEKS)
    # How much of the period is before the selected date.
    timeline_before = models.PositiveSmallIntegerField(choices=TIMELINE_BEFORE_CHOICES, default=20)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'board'], name='unique_board_preference')]

    def __str__(self):
        return f'{self.user}: {self.board}'


class BoardBackground(TenantModel):
    """What is displayed behind the columns. A board without one has a tint of its own color."""

    SOLID, WAVES, TRIANGLES, BUBBLES, GLOW, PHOTO = 'solid', 'waves', 'triangles', 'bubbles', 'glow', 'photo'
    STYLE_CHOICES = [
        (SOLID, _('Solid color')),
        (WAVES, _('Waves')),
        (TRIANGLES, _('Triangles')),
        (BUBBLES, _('Bubbles')),
        (GLOW, _('Glow')),
        (PHOTO, _('Photo')),
    ]
    PHOTO_WIDTHS = (640, 1280, 1920, 2560)

    board = models.OneToOneField(Board, on_delete=models.CASCADE, related_name='background', verbose_name=_('board'))
    style = models.CharField(_('style'), max_length=10, choices=STYLE_CHOICES)
    color = models.CharField(_('color'), max_length=10, choices=COLOR_CHOICES, blank=True)
    seed = models.PositiveIntegerField(null=True, blank=True)
    photo_code = models.CharField(max_length=64, blank=True)
    photo_url = models.URLField(max_length=1000, blank=True)
    photographer_name = models.CharField(max_length=200, blank=True)
    photographer_url = models.URLField(max_length=500, blank=True)

    view_permission = BOARDS_VIEW
    manage_permission = BOARDS_MANAGE
    organization_path = 'board__organization'
    board_path = 'board'

    class Meta:
        verbose_name = _('background')

    def __str__(self):
        if self.style == self.PHOTO:
            return str(_('Photo by %(name)s') % {'name': self.photographer_name})
        return str(self.get_color_display() if self.style == self.SOLID else self.get_style_display())

    @property
    def image_url(self):
        if self.style == self.PHOTO:
            return self.get_photo_url(self.PHOTO_WIDTHS[-2])
        return '' if self.style == self.SOLID else reverse('background_image', args=[self.style, self.seed])

    @property
    def preview_url(self):
        return self.get_photo_url(self.PHOTO_WIDTHS[0]) if self.style == self.PHOTO else self.image_url

    @property
    def image_sizes(self):
        """The same photo in several widths, for the browser to choose from."""
        if self.style != self.PHOTO:
            return ''
        return ', '.join(f'{self.get_photo_url(width)} {width}w' for width in self.PHOTO_WIDTHS)

    def get_photo_url(self, width):
        return f'{self.photo_url}&auto=format&fit=max&q=75&w={width}'


class BoardItem(TenantModel):
    """Anything inside a board. Seeing the board is enough to see it."""

    view_permission = BOARDS_VIEW

    class Meta:
        abstract = True


class Column(BoardItem):
    board = models.ForeignKey(Board, on_delete=models.CASCADE, related_name='columns')
    name = models.CharField(_('name'), max_length=100)
    card_limit = models.PositiveSmallIntegerField(
        _('card limit'), null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(999)])
    position = models.PositiveIntegerField(default=0)
    archived_at = models.DateTimeField(null=True, editable=False)

    manage_permission = COLUMNS_MANAGE
    organization_path = 'board__organization'
    board_path = 'board'

    class Meta:
        verbose_name = _('column')
        ordering = ['position', 'created']

    def __str__(self):
        return self.name


class Label(BoardItem):
    board = models.ForeignKey(Board, on_delete=models.CASCADE, related_name='labels')
    name = models.CharField(_('name'), max_length=50)
    color = models.CharField(_('color'), max_length=10, choices=COLOR_CHOICES, default=DEFAULT_COLOR)

    manage_permission = LABELS_MANAGE
    organization_path = 'board__organization'
    board_path = 'board'

    class Meta:
        verbose_name = _('label')
        ordering = ['name', 'created']
        constraints = [
            models.UniqueConstraint(
                fields=['board', 'name'], name='unique_label_name',
                violation_error_message=_('A label with this name already exists.'),
            ),
        ]

    def __str__(self):
        return self.name


class Epic(BoardItem):
    """A goal that takes several cards. Only for boards in Scrum mode."""

    board = models.ForeignKey(Board, on_delete=models.CASCADE, related_name='epics')
    name = models.CharField(_('name'), max_length=100)
    color = models.CharField(_('color'), max_length=10, choices=COLOR_CHOICES, default=DEFAULT_COLOR)

    manage_permission = EPICS_MANAGE
    organization_path = 'board__organization'
    board_path = 'board'

    class Meta:
        verbose_name = _('epic')
        ordering = ['name', 'created']
        constraints = [
            models.UniqueConstraint(
                fields=['board', 'name'], name='unique_epic_name',
                violation_error_message=_('An epic with this name already exists.')),
        ]

    def __str__(self):
        return self.name


class Sprint(BoardItem):
    class Status(models.TextChoices):
        PLANNED = 'planned', _('Planned')
        ACTIVE = 'active', _('Active')
        COMPLETED = 'completed', _('Completed')

    board = models.ForeignKey(Board, on_delete=models.CASCADE, related_name='sprints')
    name = models.CharField(_('name'), max_length=100)
    goal = models.TextField(_('goal'), max_length=1000, validators=[MaxLengthValidator(1000)], blank=True)
    start_date = models.DateField(_('start date'))
    end_date = models.DateField(_('end date'))
    status = models.CharField(_('status'), max_length=10, choices=Status, default=Status.PLANNED, editable=False)
    # Saved when the sprint starts and ends, because the cards may change later.
    points_planned = models.PositiveIntegerField(default=0, editable=False)
    points_completed = models.PositiveIntegerField(default=0, editable=False)
    cards_planned = models.PositiveIntegerField(default=0, editable=False)
    cards_completed = models.PositiveIntegerField(default=0, editable=False)
    completed_at = models.DateTimeField(null=True, editable=False)

    manage_permission = SPRINTS_MANAGE
    organization_path = 'board__organization'
    board_path = 'board'

    class Meta:
        verbose_name = _('sprint')
        ordering = ['start_date', 'created']
        constraints = [
            models.UniqueConstraint(
                fields=['board'], condition=models.Q(status='active'), name='unique_active_sprint',
                violation_error_message=_('Complete the active sprint first.')),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValidationError({'end_date': _('The end date must not be before the start date.')})


class SprintDay(BaseModel):
    """The work left at the end of each day of a sprint, for its chart."""

    sprint = models.ForeignKey(Sprint, on_delete=models.CASCADE, related_name='days')
    date = models.DateField()
    points = models.PositiveIntegerField()
    cards = models.PositiveIntegerField()

    class Meta:
        ordering = ['date']
        constraints = [models.UniqueConstraint(fields=['sprint', 'date'], name='unique_sprint_day')]

    def __str__(self):
        return f'{self.sprint}: {self.date}'


class Card(BoardItem):
    class Type(models.TextChoices):
        STORY = 'story', _('Story')
        TASK = 'task', _('Task')
        BUG = 'bug', _('Bug')

    POINTS = [1, 2, 3, 5, 8, 13, 21]

    column = models.ForeignKey(Column, on_delete=models.CASCADE, related_name='cards', verbose_name=_('column'))
    title = models.CharField(_('title'), max_length=250)
    description = models.TextField(
        _('description'), max_length=50000, validators=[MaxLengthValidator(50000)], blank=True)
    # A question that only a person can answer. Empty when there is none pending.
    decision_request = models.CharField(_('decision request'), max_length=500, blank=True)
    # Changes with each request, even when the question is the same, so an answer is never recorded for another one.
    decision_key = models.UUIDField(default=uuid4, editable=False)
    start_date = models.DateField(_('start date'), null=True, blank=True)
    due_date = models.DateField(_('due date'), null=True, blank=True)
    completed = models.BooleanField(_('completed'), default=False)
    labels = models.ManyToManyField(Label, blank=True, related_name='cards', verbose_name=_('labels'))
    assignees = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name='assigned_cards', verbose_name=_('assignees'))
    position = models.PositiveIntegerField(default=0)
    # Increases with each change of the content, to detect edits based on an outdated copy.
    version = models.PositiveIntegerField(default=1)
    archived_at = models.DateTimeField(null=True, editable=False)
    entered_column_at = models.DateTimeField(default=timezone.now, editable=False)
    # Used only in Scrum mode, and kept when the board leaves it.
    type = models.CharField(_('type'), max_length=10, choices=Type, default=Type.TASK)
    points = models.PositiveSmallIntegerField(
        _('points'), null=True, blank=True, choices=[(value, str(value)) for value in POINTS])
    epic = models.ForeignKey(
        Epic, on_delete=models.SET_NULL, null=True, blank=True, related_name='cards', verbose_name=_('epic'))
    sprint = models.ForeignKey(
        Sprint, on_delete=models.SET_NULL, null=True, blank=True, related_name='cards', verbose_name=_('sprint'))
    # Order in the backlog and in the planned sprints.
    rank = models.PositiveIntegerField(default=0, editable=False)

    manage_permission = CARDS_MANAGE
    organization_path = 'column__board__organization'
    board_path = 'column__board'

    class Meta:
        verbose_name = _('card')
        ordering = ['position', 'created']

    def __str__(self):
        return self.title

    def clean(self):
        if self.start_date and self.due_date and self.start_date > self.due_date:
            raise ValidationError({'due_date': _('The due date must not be before the start date.')})

    @property
    def days_in_column(self):
        return (timezone.localdate() - timezone.localdate(self.entered_column_at)).days

    @property
    def due_status(self):
        if not self.due_date:
            return ''
        if self.completed:
            return 'completed'
        today = timezone.localdate()
        if self.due_date < today:
            return 'overdue'
        return 'soon' if self.due_date <= today + timedelta(days=DUE_SOON_DAYS) else 'later'


class Checklist(BoardItem):
    card = models.ForeignKey(Card, on_delete=models.CASCADE, related_name='checklists')
    title = models.CharField(_('title'), max_length=100)
    position = models.PositiveIntegerField(default=0)

    manage_permission = CARDS_MANAGE
    organization_path = 'card__column__board__organization'
    board_path = 'card__column__board'
    activity_parent_field = 'card'

    class Meta:
        verbose_name = _('checklist')
        ordering = ['position', 'created']

    def __str__(self):
        return self.title


class ChecklistItem(BoardItem):
    checklist = models.ForeignKey(Checklist, on_delete=models.CASCADE, related_name='items')
    text = models.CharField(_('text'), max_length=250)
    completed = models.BooleanField(_('completed'), default=False)
    position = models.PositiveIntegerField(default=0)

    manage_permission = CARDS_MANAGE
    organization_path = 'checklist__card__column__board__organization'
    board_path = 'checklist__card__column__board'
    activity_parent_field = 'checklist__card'

    class Meta:
        verbose_name = _('checklist item')
        ordering = ['position', 'created']

    def __str__(self):
        return self.text


class Attachment(BoardItem):
    card = models.ForeignKey(Card, on_delete=models.CASCADE, related_name='attachments')
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    # A copy that keeps the name after the author is deleted.
    author_name = models.CharField(max_length=150, editable=False)
    name = models.CharField(_('name'), max_length=250)
    size = models.PositiveBigIntegerField()
    content_type = models.CharField(max_length=150)
    has_thumbnail = models.BooleanField(default=False)
    # Inside the folder of attachments: account, year, month and the uuid of the file.
    path = models.CharField(max_length=100, editable=False)

    manage_permission = CARDS_MANAGE
    organization_path = 'card__column__board__organization'
    board_path = 'card__column__board'
    activity_parent_field = 'card'

    class Meta:
        verbose_name = _('attachment')
        ordering = ['created']

    def __str__(self):
        return self.name

    @property
    def file_path(self):
        return settings.ATTACHMENTS_ROOT / self.path

    @property
    def thumbnail_path(self):
        return settings.ATTACHMENTS_ROOT / f'{self.path}.thumbnail'


class Table(BoardItem):
    """The table of a card. Its rows are described by typed columns."""

    card = models.OneToOneField(Card, on_delete=models.CASCADE, related_name='table')
    title_column = models.ForeignKey(
        'TableColumn', on_delete=models.SET_NULL, null=True, blank=True, related_name='+', verbose_name=_('title column'))
    show_row_summary = models.BooleanField(_('row summary'), default=False)
    # Calculated after each change, so that boards display the summaries without loading the rows.
    totals = models.JSONField(default=dict, editable=False)

    manage_permission = CARDS_MANAGE
    organization_path = 'card__column__board__organization'
    board_path = 'card__column__board'
    activity_parent_field = 'card'

    class Meta:
        verbose_name = _('table')

    def __str__(self):
        return self.card.title


class TableColumn(BoardItem):
    TEXT = 'text'
    NUMBER = 'number'
    DATE = 'date'
    OPTION = 'option'
    CHECKBOX = 'checkbox'
    LINK = 'link'
    TYPE_CHOICES = [
        (TEXT, _('Text')), (NUMBER, _('Number')), (DATE, _('Date')), (OPTION, _('Option')),
        (CHECKBOX, _('Checkbox')), (LINK, _('Link')),
    ]
    SUM = 'sum'
    AVERAGE = 'average'
    LOWEST = 'lowest'
    HIGHEST = 'highest'
    COUNT = 'count'
    EARLIEST = 'earliest'
    LATEST = 'latest'
    SUMMARY_CHOICES = [
        (SUM, _('Sum')), (AVERAGE, _('Average')), (LOWEST, _('Lowest')), (HIGHEST, _('Highest')),
        (COUNT, _('Count')), (EARLIEST, _('Earliest')), (LATEST, _('Latest')),
    ]
    SUMMARIES = {
        NUMBER: [SUM, AVERAGE, LOWEST, HIGHEST], DATE: [EARLIEST, LATEST], OPTION: [COUNT], CHECKBOX: [COUNT],
    }

    table = models.ForeignKey(Table, on_delete=models.CASCADE, related_name='columns')
    name = models.CharField(_('name'), max_length=100)
    type = models.CharField(_('type'), max_length=10, choices=TYPE_CHOICES, default=TEXT)
    options = models.JSONField(_('options'), default=list, blank=True)
    decimal_places = models.PositiveSmallIntegerField(
        _('decimal places'), default=0, validators=[MaxValueValidator(6)])
    symbol = models.CharField(_('symbol'), max_length=10, blank=True)
    summary = models.CharField(_('column summary'), max_length=10, choices=SUMMARY_CHOICES, blank=True)
    in_row_summary = models.BooleanField(_('included in the row summary'), default=True)
    is_hidden = models.BooleanField(_('hidden'), default=False)
    position = models.PositiveIntegerField(default=0)

    manage_permission = CARDS_MANAGE
    organization_path = 'table__card__column__board__organization'
    board_path = 'table__card__column__board'
    activity_parent_field = 'table__card'

    class Meta:
        verbose_name = _('table column')
        ordering = ['position', 'created']
        constraints = [
            models.UniqueConstraint(
                'table', Lower('name'), name='unique_table_column_name',
                violation_error_message=_('A column with this name already exists.'),
            ),
        ]

    def __str__(self):
        return self.name

    @property
    def key(self):
        """The name of the column in the values of the rows."""
        return str(self.uuid)


class TableRow(BoardItem):
    table = models.ForeignKey(Table, on_delete=models.CASCADE, related_name='rows')
    # By the uuid of the column. Empty cells are absent, and numbers are text, to keep their exact value.
    values = models.JSONField(default=dict, blank=True)
    position = models.PositiveIntegerField(default=0)
    version = models.PositiveIntegerField(default=1)

    manage_permission = CARDS_MANAGE
    organization_path = 'table__card__column__board__organization'
    board_path = 'table__card__column__board'
    activity_parent_field = 'table__card'

    class Meta:
        verbose_name = _('table row')
        ordering = ['position', 'created']

    def __str__(self):
        column = self.table.title_column
        return str(self.values.get(column.key, '') if column else '') or 'Untitled row'


class Comment(BoardItem):
    card = models.ForeignKey(Card, on_delete=models.CASCADE, related_name='comments')
    # Empty for comments of automations.
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    # Copies that keep the comment readable after the author is deleted.
    author_name = models.CharField(max_length=150, editable=False)
    author_is_assistant = models.BooleanField(default=False, editable=False)
    text = models.TextField(_('text'), max_length=10000, validators=[MaxLengthValidator(10000)])
    edited_at = models.DateTimeField(null=True, editable=False)

    manage_permission = COMMENTS_MANAGE
    organization_path = 'card__column__board__organization'
    board_path = 'card__column__board'
    activity_parent_field = 'card'

    class Meta:
        verbose_name = _('comment')
        ordering = ['created']

    def __str__(self):
        return self.text if len(self.text) <= 80 else f'{self.text[:77]}...'
