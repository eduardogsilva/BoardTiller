"""Boards and cards of a person, wherever they are."""
from datetime import timedelta

from django.utils import timezone
from django.utils.translation import gettext as _

from boards.models import Board, BoardPreference, Card
from boards.queries import search_cards, with_counts

RESULTS_SIZE = 50
RECENT_BOARDS_SIZE = 4


def get_open_cards(user):
    """Cards that are not archived, in the boards the person can open."""
    return Card.objects.filter(
        uuid__in=Card.objects.accessible_by(user).values('uuid'), archived_at=None, column__archived_at=None)


def with_details(cards):
    return with_counts(cards).select_related('column__board__organization').prefetch_related('labels', 'assignees')


def search(user, text):
    """The boards and the cards found, and the total of cards."""
    boards = Board.objects.accessible_by(user).select_related('organization')
    for word in text.split():
        boards = boards.filter(name__unaccent__icontains=word)
    cards = search_cards(get_open_cards(user), text)
    return boards[:RESULTS_SIZE], with_details(cards).order_by('-updated')[:RESULTS_SIZE], cards.count()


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
