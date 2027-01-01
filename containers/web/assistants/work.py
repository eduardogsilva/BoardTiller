"""What an assistant did in a period, grouped by board and card, for a person to review."""
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _

from activity.queries import add_links, get_visible_entries
from activity.sentences import get_change

MAX_ENTRIES = 1000
PERIODS = {'1': 1, '7': 7, '30': 30}


def get_period(assistant, value):
    """The selected option and when it starts. Without a review yet, the default is the last 7 days."""
    if value in PERIODS:
        return value, timezone.now() - timedelta(days=PERIODS[value])
    if assistant.reviewed_at:
        return 'review', assistant.reviewed_at
    return '7', timezone.now() - timedelta(days=PERIODS['7'])


def count(entries):
    """Totals by type of change, without those that are zero."""
    totals = {
        _('Cards created'): sum(entry.object_type == 'card' and entry.action == 'created' for entry in entries),
        _('Cards completed'): sum(
            entry.object_type == 'card' and get_change(entry, 'completed', 'after') == 'Yes' for entry in entries),
        _('Cards moved'): sum(entry.object_type == 'card' and entry.action == 'moved' for entry in entries),
        _('Comments'): sum(entry.object_type == 'comment' and entry.action == 'created' for entry in entries),
        _('Total changes'): len(entries),
    }
    return [(name, total) for name, total in totals.items() if total]


def summarize(user, assistant, since):
    entries = get_visible_entries(user, assistant, Q(user=assistant.user, created__gte=since)).exclude(
        object_type='user')
    total = entries.count()
    entries = add_links(user, entries[:MAX_ENTRIES])
    boards = {}
    for entry in entries:
        board = boards.setdefault(entry.board_uuid, {
            'name': entry.board_name or _('Other changes'), 'url': entry.board_url, 'cards': {}})
        card = board['cards'].setdefault(entry.card_uuid, {
            'name': '', 'url': entry.card_url, 'entries': []})
        if entry.card_uuid and not card['name']:
            card['name'] = entry.object_name if entry.object_type == 'card' else entry.parent_name
        card['entries'].append(entry)
    return {
        'totals': count(entries), 'hidden': total - len(entries),
        'boards': [{**board, 'cards': list(board['cards'].values())} for board in boards.values()],
    }
