from django.db.models import Q
from django.urls import reverse

from activity.models import ActivityEntry
from assistants.models import Assistant
from boards.models import Board, Card
from core.permissions import ASSISTANTS_MANAGE, INTEGRATIONS_MANAGE, MEMBERS_MANAGE, ORGANIZATIONS_TRANSFER
from integrations.models import Integration
from tenancy.access import user_can
from tenancy.models import Organization

RESTRICTED_PERMISSIONS = [MEMBERS_MANAGE, ASSISTANTS_MANAGE, INTEGRATIONS_MANAGE, ORGANIZATIONS_TRANSFER]


def get_visible_entries(user, target, condition):
    """Entries of an object the user can already see. Those about access are only for those who manage it."""
    entries = ActivityEntry.objects.filter(condition, tenant=target.tenant).select_related('user', 'organization')
    if not user_can(user, MEMBERS_MANAGE, target):
        entries = entries.exclude(permission__in=RESTRICTED_PERMISSIONS)
    return entries


def get_accessible(model, user, uuids):
    return set(model.objects.accessible_by(user).filter(uuid__in=uuids - {None}).values_list('uuid', flat=True))


def add_links(user, entries):
    """Loads the entries with links to what they mention. What was deleted or the user cannot see has no link."""
    entries = list(entries)
    cards = get_accessible(Card, user, {entry.card_uuid for entry in entries})
    boards = get_accessible(Board, user, {entry.board_uuid for entry in entries})
    organizations = get_accessible(
        Organization, user, {entry.organization.uuid for entry in entries if entry.organization})
    integrations = get_accessible(
        Integration, user, {entry.object_uuid for entry in entries if entry.object_type == 'integration'})
    assistants = Assistant.objects.accessible_by(user).filter(
        Q(uuid__in={entry.assistant_uuid for entry in entries} - {None})
        | Q(user__in={entry.user for entry in entries if entry.user_is_assistant and entry.user})).select_related('user')
    assistant_uuids = {assistant.uuid for assistant in assistants}
    authors = {assistant.user: assistant.uuid for assistant in assistants}
    for entry in entries:
        entry.card_url = reverse('card_detail', args=[entry.card_uuid]) if entry.card_uuid in cards else ''
        entry.board_url = reverse('board_detail', args=[entry.board_uuid]) if entry.board_uuid in boards else ''
        organization = entry.organization.uuid if entry.organization else None
        organization_url = (
            reverse('organization_detail', args=[organization]) if organization in organizations else '')
        assistant_url = (
            reverse('assistant_detail', args=[entry.assistant_uuid]) if entry.assistant_uuid in assistant_uuids else '')
        entry.author_url = reverse('assistant_detail', args=[authors[entry.user]]) if entry.user in authors else ''
        entry.place_url = entry.board_url if entry.board_uuid else organization_url
        entry.object_url = {
            'organization': organization_url, 'assistant': assistant_url, 'apikey': assistant_url,
            'connection': assistant_url,
            'integration': (
                reverse('integration_detail', args=[entry.object_uuid]) if entry.object_uuid in integrations else ''),
            'board': entry.board_url, 'label': entry.board_url, 'epic': entry.board_url, 'sprint': entry.board_url,
            'column': f'{entry.board_url}#column-{entry.object_uuid}' if entry.board_url else '',
        }.get(entry.object_type, '')
    return entries
