from django.urls import reverse

from activity.models import ActivityEntry
from boards.models import Board, Card
from core.permissions import ASSISTANTS_MANAGE, MEMBERS_MANAGE
from tenancy.access import user_can

RESTRICTED_PERMISSIONS = [MEMBERS_MANAGE, ASSISTANTS_MANAGE]


def get_visible_entries(user, target, condition):
    """Entries of an object the user can already see. Those about access are only for those who manage it."""
    entries = ActivityEntry.objects.filter(condition, tenant=target.tenant).select_related('user', 'organization')
    if not user_can(user, MEMBERS_MANAGE, target):
        entries = entries.exclude(permission__in=RESTRICTED_PERMISSIONS)
    return entries


def add_links(user, entries):
    """Loads the entries with links to their cards and boards. What was deleted or the user cannot see has no link."""
    entries = list(entries)
    cards = set(Card.objects.accessible_by(user).filter(
        uuid__in={entry.card_uuid for entry in entries}).values_list('uuid', flat=True))
    boards = set(Board.objects.accessible_by(user).filter(
        uuid__in={entry.board_uuid for entry in entries}).values_list('uuid', flat=True))
    for entry in entries:
        entry.card_url = reverse('card_detail', args=[entry.card_uuid]) if entry.card_uuid in cards else ''
        entry.board_url = reverse('board_detail', args=[entry.board_uuid]) if entry.board_uuid in boards else ''
    return entries
