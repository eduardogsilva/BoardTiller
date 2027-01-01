"""Boards and cards of a person, wherever they are."""
import html
from datetime import timedelta

from django.db.models import prefetch_related_objects
from django.utils import timezone
from django.utils.html import strip_tags
from django.utils.translation import gettext as _

from boards.cell_matching import simplify
from boards.models import Board, BoardPreference, Card
from boards.queries import search_cards, with_counts
from boards.table_display import format_value, get_displayed_words
from core.markdown import render_markdown

RESULTS_SIZE = 50
RECENT_BOARDS_SIZE = 4
EXCERPT_SIZE = 160
EXCERPT_START = 40


def get_open_cards(user):
    """Cards that are not archived, in the boards the person can open."""
    return Card.objects.filter(
        uuid__in=Card.objects.accessible_by(user).values('uuid'), archived_at=None, column__archived_at=None)


def with_details(cards):
    return with_counts(cards).select_related('column__board__organization').prefetch_related('labels', 'assignees')


def get_row_text(columns, row):
    values = [(column, row.values[column.key]) for column in columns if column.key in row.values]
    return ', '.join(
        format_value(column, value) if column == columns[0] else f'{column.name}: {format_value(column, value)}'
        for column, value in values)


def get_texts(card, words):
    """The texts of a card, besides its title: the place of each one, and numbers and dates found in other formats."""
    yield _('Description'), html.unescape(strip_tags(render_markdown(card.description))), []
    for checklist in card.checklists.all():
        for item in checklist.items.all():
            yield checklist.title, item.text, []
    for comment in card.comments.all():
        yield _('Comment by %(name)s') % {'name': comment.author_name}, html.unescape(
            strip_tags(render_markdown(comment.text))), []
    if hasattr(card, 'table'):
        columns = list(card.table.columns.all())
        for row in card.table.rows.all():
            yield _('Table'), get_row_text(columns, row), get_displayed_words(words, columns, row)


def cut(text, words):
    """The part of a text around the first word found."""
    text = ' '.join(text.split())
    found = [position for word in words if (position := simplify(text).find(word)) >= 0]
    start = max(min(found, default=0) - EXCERPT_START, 0)
    part = text[start:start + EXCERPT_SIZE]
    return ('...' if start else '') + part + ('...' if start + EXCERPT_SIZE < len(text) else '')


def add_excerpts(cards, text):
    """Shows where the words were found in the cards whose title does not have all of them."""
    words = simplify(text).split()
    missing = {}
    for card in cards:
        missing[card.uuid] = [word for word in words if word not in simplify(card.title)]
    incomplete = [card for card in cards if missing[card.uuid]]
    prefetch_related_objects(
        incomplete, 'checklists__items', 'comments', 'table__columns', 'table__rows')
    for card in incomplete:
        found = []
        for place, content, displayed in get_texts(card, missing[card.uuid]):
            simplified = simplify(content)
            matches = [word for word in missing[card.uuid] if word in simplified] + displayed
            if len(matches) > len(found):
                found = matches
                card.excerpt_place, card.excerpt = place, cut(content, [simplify(word) for word in matches])
                card.excerpt_match = ' '.join(matches)
    return cards


def search(user, text):
    """The boards and the cards found, and the total of cards."""
    boards = Board.objects.accessible_by(user).select_related('organization')
    for word in text.split():
        boards = boards.filter(name__unaccent__icontains=word)
    cards = search_cards(get_open_cards(user), text)
    found = list(with_details(cards).order_by('-updated')[:RESULTS_SIZE])
    return boards[:RESULTS_SIZE], add_excerpts(found, text), cards.count()


def get_my_cards(user):
    return get_open_cards(user).filter(assignees=user, completed=False)


def get_pending_decisions(user):
    return get_open_cards(user).exclude(decision_request='')


def group_by_due_date(cards):
    today = timezone.localdate()
    groups = [
        {'name': _('Overdue'), 'cards': [], 'is_overdue': True}, {'name': _('Today'), 'cards': []},
        {'name': _('Next 7 days'), 'cards': []}, {'name': _('Later'), 'cards': []},
        {'name': _('No due date'), 'cards': []},
    ]
    for card in cards:
        if card.due_date is None:
            position = 4
        elif card.due_date < today:
            position = 0
        elif card.due_date == today:
            position = 1
        else:
            position = 2 if card.due_date <= today + timedelta(days=7) else 3
        groups[position]['cards'].append(card)
    return [group for group in groups if group['cards']]


def save_opened(user, board):
    """Does not change "updated", so the other pages of this board do not refresh."""
    values = {'opened_at': timezone.now()}
    if not BoardPreference.objects.filter(user=user, board=board).update(**values):
        BoardPreference.objects.get_or_create(user=user, board=board, defaults=values)


def get_highlights(user, boards):
    """The favorites and, when there are many boards, the last ones opened."""
    found = {board.uuid: board for board in boards}
    preferences = BoardPreference.objects.filter(user=user, board__uuid__in=found).select_related('board')
    favorites = [found[item.board.uuid] for item in preferences if item.is_favorite]
    recent = []
    if len(found) > RECENT_BOARDS_SIZE:
        opened = sorted(
            (item for item in preferences if item.opened_at and not item.is_favorite),
            key=lambda item: item.opened_at, reverse=True)
        recent = [found[item.board.uuid] for item in opened[:RECENT_BOARDS_SIZE]]
    return sorted(favorites, key=lambda board: board.name.lower()), recent
