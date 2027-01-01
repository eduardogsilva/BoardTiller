from datetime import timedelta

from django.db.models import Count, Exists, F, Func, OuterRef, Prefetch, Q, Subquery, TextField
from django.db.models.functions import Cast, Coalesce
from django.utils import timezone

from boards.cell_matching import get_stored_pattern
from boards.forms import DueFilter
from boards.models import Attachment, Card, ChecklistItem, Column, Comment, Sprint, TableColumn, TableRow

MAX_SEARCH = 200
MAX_SEARCH_WORDS = 10


def count_subquery(queryset):
    return Coalesce(Subquery(queryset.order_by().values('card_reference').annotate(total=Count('pk')).values('total')), 0)


class CellTexts(Func):
    """The values of a row as a JSON list, without the names of the columns."""

    def as_postgresql(self, compiler, connection):
        return self.as_sql(compiler, connection, template="jsonb_path_query_array(%(expressions)s, '$.*')")

    def as_sqlite(self, compiler, connection):
        return self.as_sql(
            compiler, connection, template='(SELECT json_group_array(value) FROM json_each(%(expressions)s))')


def with_counts(cards):
    items = ChecklistItem.objects.filter(checklist__card=OuterRef('pk')).annotate(card_reference=OuterRef('pk'))
    comments = Comment.objects.filter(card=OuterRef('pk')).annotate(card_reference=OuterRef('pk'))
    attachments = Attachment.objects.filter(card=OuterRef('pk')).annotate(card_reference=OuterRef('pk'))
    return cards.annotate(
        items_total=count_subquery(items), items_completed=count_subquery(items.filter(completed=True)),
        comments_total=count_subquery(comments), attachments_total=count_subquery(attachments),
    ).select_related('table', 'epic', 'sprint').prefetch_related('labels', 'assignees', 'table__columns')


def search_cards(cards, search):
    """The cards with all the words, in any order and in any of their texts. Accents make no difference."""
    related = [
        (Comment.objects.filter(card=OuterRef('pk')), 'text'),
        (ChecklistItem.objects.filter(checklist__card=OuterRef('pk')), 'text'),
        (TableRow.objects.filter(table__card=OuterRef('pk')).annotate(
            cells=Cast(CellTexts(F('values')), TextField())), 'cells'),
    ]
    for word in search.split()[:MAX_SEARCH_WORDS]:
        found = Q(title__unaccent__icontains=word) | Q(description__unaccent__icontains=word)
        for queryset, field in related:
            found |= Q(Exists(queryset.filter(**{f'{field}__unaccent__icontains': word})))
        # Numbers and dates of tables are stored in a single format, and searched as the person reads them.
        pattern = get_stored_pattern(word)
        if pattern:
            found |= Q(Exists(related[-1][0].filter(cells__regex=pattern)))
        found |= Q(Exists(TableColumn.objects.filter(table__card=OuterRef('pk'), symbol__iexact=word)))
        cards = cards.filter(found)
    return cards


def filter_cards(cards, search='', label=None, assignee=None, due='', epic=None, is_waiting=False):
    if search:
        cards = search_cards(cards, search)
    if label:
        cards = cards.filter(labels=label)
    if assignee:
        cards = cards.filter(assignees=assignee)
    if epic:
        cards = cards.filter(epic=epic)
    if is_waiting:
        cards = cards.exclude(decision_request='')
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
