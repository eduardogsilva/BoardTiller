from datetime import timedelta

from django.db.models import Count, OuterRef, Prefetch, Q, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone

from boards.forms import DueFilter
from boards.models import Attachment, Card, ChecklistItem, Column, Comment, Sprint


def count_subquery(queryset):
    return Coalesce(Subquery(queryset.order_by().values('card_reference').annotate(total=Count('pk')).values('total')), 0)


def with_counts(cards):
    items = ChecklistItem.objects.filter(checklist__card=OuterRef('pk')).annotate(card_reference=OuterRef('pk'))
    comments = Comment.objects.filter(card=OuterRef('pk')).annotate(card_reference=OuterRef('pk'))
    attachments = Attachment.objects.filter(card=OuterRef('pk')).annotate(card_reference=OuterRef('pk'))
    return cards.annotate(
        items_total=count_subquery(items), items_completed=count_subquery(items.filter(completed=True)),
        comments_total=count_subquery(comments), attachments_total=count_subquery(attachments),
    ).select_related('table', 'epic', 'sprint').prefetch_related('labels', 'assignees', 'table__columns')


def filter_cards(cards, search='', label=None, assignee=None, due='', epic=None):
    if search:
        cards = cards.filter(Q(title__icontains=search) | Q(description__icontains=search))
    if label:
        cards = cards.filter(labels=label)
    if assignee:
        cards = cards.filter(assignees=assignee)
    if epic:
        cards = cards.filter(epic=epic)
    today = timezone.localdate()
    if due == DueFilter.OVERDUE:
        cards = cards.filter(due_date__lt=today, completed=False)
    elif due == DueFilter.WEEK:
        cards = cards.filter(due_date__gte=today, due_date__lte=today + timedelta(days=7), completed=False)
    elif due == DueFilter.NONE:
        cards = cards.filter(due_date=None)
    return cards


def get_columns(board, **filters):
    """The active columns of a board with their active cards, ready to display. In Scrum mode, those of the sprint."""
    cards = Card.objects.filter(archived_at=None)
    total = Q(cards__archived_at=None)
    if board.is_scrum:
        cards = cards.filter(sprint__status=Sprint.Status.ACTIVE)
        total &= Q(cards__sprint__status=Sprint.Status.ACTIVE)
    cards = with_counts(filter_cards(cards, **filters))
    # Django ignores the ordering of the model in queries that group rows, such as this count.
    return Column.objects.filter(board=board, archived_at=None).annotate(
        cards_total=Count('cards', filter=total)).prefetch_related(
        Prefetch('cards', queryset=cards, to_attr='active_cards')).order_by('position', 'created')
