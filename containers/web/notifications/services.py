"""Creates the notifications from the activity log, so every change of a card can notify the people involved."""

import re
import zoneinfo
from datetime import timedelta

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from activity.models import ActivityEntry
from core.permissions import BOARDS_VIEW
from notifications.models import Kind, MutedBoard, Notification
from notifications.push import schedule
from notifications.queries import get_settings
from tenancy.access import user_can

GROUPING_TIME = timedelta(minutes=10)
# Changes that say nothing about the work itself.
IGNORED_ACTIONS = ('reordered', 'deleted')
DUE_NOTICE_HOUR = 8


def find_mentions(text, users):
    """The users whose name or username follows an @. Longer names first, so "@Ana Paula" does not mention "Ana"."""
    names = {}
    for user in users:
        for name in {user.username.lower(), str(user).lower()}:
            names.setdefault(name, set()).add(user)
    mentioned = set()
    for name in sorted(names, key=len, reverse=True):
        pattern = re.compile(rf'(?<![\w@])@{re.escape(name)}(?!\w)', re.IGNORECASE)
        text, total = pattern.subn(' ', text)
        if total:
            mentioned |= names[name]
    return mentioned


def get_followers(card):
    """Who considers the card as theirs: the assignees and the person who created it."""
    creation = ActivityEntry.objects.filter(
        object_uuid=card.uuid, action='created').select_related('user').first()
    creator = {creation.user} if creation and creation.user else set()
    return set(card.assignees.all()) | creator


def get_deciders(card, authors):
    """The people who follow the card or, without any, the administrators of the board."""
    from tenancy.services import get_members
    people = {user for user in get_followers(card) if user.is_person} - authors
    return people or {
        member['user'] for member in get_members(card.scope_board)
        if member.get('is_owner') or member['role'] == 'admin'} - authors


def is_reachable(user, board):
    return (user.is_person and user.is_active and user_can(user, BOARDS_VIEW, board)
            and not MutedBoard.objects.filter(user=user, board=board).exists())


def add_notification(user, card, kind, entry):
    recent = Notification.objects.filter(
        user=user, card=card, kind=kind, entry__user=entry.user, read_at=None, emailed_at=None,
        updated__gte=timezone.now() - GROUPING_TIME,
    ).first()
    if recent:
        recent.entry = entry
        recent.total = F('total') + 1
        recent.save()
        schedule(recent)
    else:
        schedule(Notification.objects.create(
            tenant=card.tenant, user=user, board=card.scope_board, card=card, kind=kind, entry=entry))


def get_mentioned(entry, comment):
    """Who is mentioned in a new comment, or who was added to an edited one."""
    mentioned = find_mentions(comment.text, get_board_people(comment.card))
    if entry.action == 'created':
        return mentioned
    previous = next((change.get('before', '') for change in entry.changes if change['field'] == 'text'), '')
    return mentioned - find_mentions(previous, mentioned)


def notify(entry, target, details, starter=None):
    """Called for every activity entry, in the same transaction."""
    if target._meta.model_name == 'card':
        card = target
    else:
        card = target.follow_path(target.activity_parent_field)
        if card is None or card._meta.model_name != 'card':
            return
    if entry.action in IGNORED_ACTIONS:
        return
    kinds = dict.fromkeys(get_followers(card), Kind.CHANGE)
    if target._meta.model_name == 'comment':
        kinds = dict.fromkeys(kinds, Kind.COMMENT) if entry.action == 'created' else {}
        kinds.update(dict.fromkeys(details['mentioned'], Kind.MENTION))
    kinds.update(dict.fromkeys(details.get('added_assignees', ()), Kind.ASSIGNED))
    if any(change['field'] == 'decision_request' and change.get('after') for change in entry.changes):
        kinds.update(dict.fromkeys(get_deciders(card, {entry.user, starter}), Kind.DECISION))
    # Nobody is notified of what they did, nor of the automations they started.
    for author in (entry.user, starter):
        kinds.pop(author, None)
    for user, kind in kinds.items():
        if user.is_integration:
            # The webhooks use this module to warn about failures.
            from integrations.webhooks import queue_event
            queue_event(user.integration, kind, card, entry)
        elif is_reachable(user, card.scope_board):
            add_notification(user, card, kind, entry)


def notify_automation(users, board, card, message):
    for user in users:
        if is_reachable(user, board):
            schedule(Notification.objects.create(
                tenant=board.tenant, user=user, board=board, card=card, kind=Kind.AUTOMATION, message=message))


def notify_integration(users, integration, notice):
    for user in users:
        if is_reachable(user, integration.board):
            schedule(Notification.objects.create(
                tenant=integration.tenant, user=user, board=integration.board, integration=integration,
                kind=Kind.INTEGRATION, message=notice))


def get_board_people(card):
    # The module of sharing records activity, which brings it here.
    from tenancy.services import get_board_users
    return get_board_users(card.scope_board)


def mark_read(user, card=None):
    unread = Notification.objects.filter(user=user, read_at=None)
    if card:
        unread = unread.filter(card=card)
    # The update date is when it was notified, so reading does not change it.
    unread.update(read_at=timezone.now())


@transaction.atomic
def save_settings(user, values, muted_boards):
    saved = get_settings(user)
    for name, value in values.items():
        setattr(saved, name, value)
    saved.save()
    MutedBoard.objects.filter(user=user).exclude(board__in=muted_boards).delete()
    for board in muted_boards:
        MutedBoard.objects.get_or_create(user=user, board=board)


def set_muted(user, board, is_muted):
    if is_muted:
        MutedBoard.objects.get_or_create(user=user, board=board)
    else:
        MutedBoard.objects.filter(user=user, board=board).delete()


def notify_due_cards():
    """Notifies each person once for each due date, on the morning of the day before, in their own time zone."""
    from boards.models import Card
    now = timezone.now()
    cards = Card.objects.filter(
        completed=False, archived_at=None, column__archived_at=None,
        due_date__range=(now.date() - timedelta(days=1), now.date() + timedelta(days=2)),
    ).select_related('column__board').prefetch_related('assignees')
    for card in cards:
        for user in get_followers(card):
            local = now.astimezone(zoneinfo.ZoneInfo(user.timezone)) if user.timezone else timezone.localtime(now)
            days = (card.due_date - local.date()).days
            if days not in (0, 1) or local.hour < DUE_NOTICE_HOUR or not is_reachable(user, card.scope_board):
                continue
            notification, is_new = Notification.objects.get_or_create(
                user=user, card=card, kind=Kind.DUE, due_date=card.due_date, defaults={
                    'tenant': card.tenant, 'board': card.scope_board})
            if is_new:
                schedule(notification)
