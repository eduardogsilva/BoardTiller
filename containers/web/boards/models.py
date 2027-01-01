from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from core.colors import COLOR_CHOICES, DEFAULT_COLOR
from core.permissions import (
    BOARDS_MANAGE, BOARDS_VIEW, CARDS_MANAGE, COLUMNS_MANAGE, COMMENTS_MANAGE, LABELS_MANAGE,
)
from tenancy.access import TenantModel

DUE_SOON_DAYS = 2


class Board(TenantModel):
    organization = models.ForeignKey(
        'tenancy.Organization', on_delete=models.CASCADE, related_name='boards', verbose_name=_('organization'))
    name = models.CharField(_('name'), max_length=100)
    description = models.TextField(
        _('description'), max_length=2000, validators=[MaxLengthValidator(2000)], blank=True)
    color = models.CharField(_('color'), max_length=10, choices=COLOR_CHOICES, default=DEFAULT_COLOR)
    has_glass = models.BooleanField(_('glass effect'), default=False)

    view_permission = BOARDS_VIEW
    manage_permission = BOARDS_MANAGE
    board_path = 'pk'

    class Meta:
        verbose_name = _('board')
        ordering = ['name', 'created']

    def __str__(self):
        return self.name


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


class Card(BoardItem):
    column = models.ForeignKey(Column, on_delete=models.CASCADE, related_name='cards', verbose_name=_('column'))
    title = models.CharField(_('title'), max_length=250)
    description = models.TextField(
        _('description'), max_length=50000, validators=[MaxLengthValidator(50000)], blank=True)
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


class Comment(BoardItem):
    card = models.ForeignKey(Card, on_delete=models.CASCADE, related_name='comments')
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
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
