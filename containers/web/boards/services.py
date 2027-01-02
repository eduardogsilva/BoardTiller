"""Every action on boards. The interface and the API call these functions, which check the permission, validate
the values and record the activity."""

from collections import Counter
from datetime import timedelta
from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, Max
from django.http import Http404
from django.utils import timezone, translation
from django.utils.translation import gettext_lazy as _

from activity.models import ActivityEntry
from activity.services import build_change, describe_fields, display_value, record, set_fields
from boards.models import Board, BoardBackground, Card, Checklist, ChecklistItem, Column, Comment, Label, Sprint
from core.colors import SUGGESTION_ORDER
from core.exceptions import ConflictError
from core.permissions import (
    BOARDS_CREATE, BOARDS_MANAGE, CARDS_MANAGE, COLUMNS_MANAGE, COMMENTS_MANAGE, LABELS_MANAGE,
)
from integrations.catalog import BoardPermission
from tenancy.access import require_actor_permission, require_permission, user_can
from tenancy.services import get_assignable_users, get_board_users, remove_lost_assignees

BOARD_FIELDS = ['name', 'description', 'color', 'assistant_instructions']
SCRUM_FIELDS = ['type', 'points', 'epic', 'sprint']
CARD_FIELDS = ['title', 'description', 'decision_request', 'start_date', 'due_date', 'completed', 'labels', 'assignees']


def lock_board(board):
    """Changes to the same board run one at a time, so positions and versions stay consistent."""
    Board.objects.select_for_update().get(uuid=board.uuid)


def begin(actor, permission, target):
    require_actor_permission(actor, permission, target)
    lock_board(target.scope_board)
    try:
        target.refresh_from_db()
    except type(target).DoesNotExist:
        raise Http404


def describe_source(source):
    """The change recorded in a copy. The name remains after the original is deleted."""
    return [{'field': 'copied_from', 'label': 'Copied from', 'after': str(source)}] if source else []


def save_new(actor, target, permission, fields, source=None):
    target.full_clean()
    target.save()
    record(actor, 'created', target, permission, describe_fields(target, fields, 'after') + describe_source(source))
    return target


def save_values(actor, target, permission, values):
    changes = set_fields(target, values)
    if changes:
        target.full_clean()
        target.save()
        record(actor, 'updated', target, permission, changes)
    return target


def next_position(queryset, field='position'):
    highest = queryset.aggregate(highest=Max(field))['highest']
    return 0 if highest is None else highest + 1


def place(target, siblings, position, field='position'):
    """Puts the object at a position (counted from 0, or None for the end) and renumbers its siblings."""
    ordered = [sibling for sibling in siblings if sibling.pk != target.pk]
    position = len(ordered) if position is None else max(0, min(position, len(ordered)))
    ordered.insert(position, target)
    for index, sibling in enumerate(ordered):
        if getattr(sibling, field) != index:
            setattr(sibling, field, index)
            type(sibling).objects.filter(uuid=sibling.uuid).update(**{field: index}, updated=timezone.now())


def get_card_fields(board):
    return CARD_FIELDS + SCRUM_FIELDS if board.is_scrum else CARD_FIELDS


# Boards

def suggest_color(organization):
    """A color no board of the organization uses yet, or one of the least used."""
    used = Counter(organization.boards.order_by().values_list('color', flat=True))
    return min(SUGGESTION_ORDER, key=lambda color: used[color])


@transaction.atomic
def create_board(actor, organization, name, description='', color=None, source=None, **values):
    require_permission(actor.user, BOARDS_CREATE, organization)
    board = Board(
        tenant=organization.tenant, organization=organization, name=name, description=description,
        color=color or suggest_color(organization), **values,
    )
    return save_new(actor, board, BOARDS_CREATE, BOARD_FIELDS, source)


@transaction.atomic
def update_board(actor, board, values):
    begin(actor, BOARDS_MANAGE, board)
    organization = values.get('organization', board.organization)
    if organization != board.organization:
        require_permission(actor.user, BOARDS_CREATE, organization)
        if organization.tenant != board.tenant:
            raise ValidationError({'organization': _('Select an organization of the same account.')})
        former_users = get_board_users(board)
        save_values(actor, board, BOARDS_MANAGE, values)
        remove_lost_assignees(actor, [board], former_users)
        return board
    return save_values(actor, board, BOARDS_MANAGE, values)


@transaction.atomic
def delete_board(actor, board):
    begin(actor, BOARDS_MANAGE, board)
    changes = describe_fields(board, BOARD_FIELDS, 'before')
    if name := get_background_name(board):
        changes.append(build_background_change(name, ''))
    record(actor, 'deleted', board, BOARDS_MANAGE, changes)
    board.delete()


def get_background_name(board):
    with translation.override('en'):
        background = BoardBackground.objects.filter(board=board).first()
        return str(background) if background else ''


def build_background_change(before, after):
    change = {'field': 'background', 'label': 'Background', 'before': before, 'after': after}
    return {key: value for key, value in change.items() if value}


@transaction.atomic
def set_background(actor, board, style='', **values):
    """Changes the background of a board. Without a style, the board returns to the tint of its color."""
    begin(actor, BOARDS_MANAGE, board)
    before = get_background_name(board)
    current = BoardBackground.objects.filter(board=board).first()
    if not style:
        if current is None:
            return
        current.delete()
    else:
        background = BoardBackground(tenant=board.tenant, board=board, style=style, **values)
        background.full_clean(validate_unique=False)
        fields = ['style', 'color', 'seed', 'photo_code']
        if current and all(getattr(current, field) == getattr(background, field) for field in fields):
            return
        if current:
            current.delete()
        background.save()
    record(actor, 'updated', board, BOARDS_MANAGE, [build_background_change(before, get_background_name(board))])


@transaction.atomic
def set_glass(actor, board, level):
    begin(actor, BOARDS_MANAGE, board)
    changes = set_fields(board, {'glass': level})
    if changes:
        board.full_clean()
        board.save()
        record(actor, 'updated', board, BOARDS_MANAGE, changes)


# Columns

def active_columns(board):
    return Column.objects.filter(board=board, archived_at=None)


@transaction.atomic
def create_column(actor, board, name, card_limit=None, source=None):
    begin(actor, COLUMNS_MANAGE, board)
    column = Column(
        tenant=board.tenant, board=board, name=name, card_limit=card_limit,
        position=next_position(active_columns(board)))
    return save_new(actor, column, COLUMNS_MANAGE, ['name', 'card_limit'], source)


@transaction.atomic
def update_column(actor, column, values):
    begin(actor, COLUMNS_MANAGE, column)
    return save_values(actor, column, COLUMNS_MANAGE, values)


@transaction.atomic
def move_column(actor, column, position=None, before=None):
    begin(actor, COLUMNS_MANAGE, column)
    require_active(column)
    siblings = list(active_columns(column.board))
    previous = [sibling.uuid for sibling in siblings]
    place(column, siblings, get_position(siblings, column, position, before))
    if previous != list(active_columns(column.board).values_list('uuid', flat=True)):
        record(actor, 'moved', column, COLUMNS_MANAGE)
    return column


# Cards

def get_active_sprint(board):
    return board.sprints.filter(status=Sprint.Status.ACTIVE).first() if board.is_scrum else None


def displayed_cards(column):
    """The cards of a column that appear on the board. In Scrum mode, only those of the active sprint."""
    cards = active_cards(column)
    return cards.filter(sprint__status=Sprint.Status.ACTIVE) if column.board.is_scrum else cards


def active_cards(column):
    return Card.objects.filter(column=column, archived_at=None)


def require_active(target):
    if target.archived_at:
        raise ValidationError(_('Archived items cannot be changed. Restore the item first.'))
    if isinstance(target, Card) and target.column.archived_at:
        raise ValidationError(_('This card is in an archived column. Restore the column first.'))


def get_position(siblings, target, position, before):
    """The position that puts the object right before another one, or the given position."""
    if before is None:
        return position
    uuids = [sibling.uuid for sibling in siblings if sibling.pk != target.pk]
    if before not in uuids:
        raise ValidationError(_('The reference item is not in this location.'))
    return uuids.index(before)


def check_card_relations(actor, board, values):
    if 'assignees' in values and actor.user and actor.user.is_integration and not actor.user.integration.allows(
            BoardPermission.ASSIGN):
        raise PermissionDenied
    if 'labels' in values and any(label.board != board for label in values['labels']):
        raise ValidationError({'labels': _('Select labels of this board.')})
    if 'assignees' in values and not set(values['assignees']) <= set(get_assignable_users(board)):
        raise ValidationError({'assignees': _('Select people or assistants with access to this board.')})
    if values.get('epic') and values['epic'].board != board:
        raise ValidationError({'epic': _('Select an epic of this board.')})
    if sprint := values.get('sprint'):
        if sprint.board != board:
            raise ValidationError({'sprint': _('Select a sprint of this board.')})
        if sprint.status == Sprint.Status.COMPLETED:
            raise ValidationError({'sprint': _('This sprint is already completed.')})


@transaction.atomic
def create_card(actor, column, title, position=None, source=None, **values):
    begin(actor, CARDS_MANAGE, column)
    require_active(column)
    check_card_relations(actor, column.board, values)
    labels = values.pop('labels', [])
    assignees = values.pop('assignees', [])
    card = Card(
        tenant=column.tenant, column=column, title=title, position=next_position(active_cards(column)),
        rank=next_position(Card.objects.filter(column__board=column.board), 'rank'), **values)
    card.full_clean()
    card.save()
    card.labels.set(labels)
    card.assignees.set(assignees)
    if position is not None:
        place(card, list(active_cards(column)), position)
    changes = describe_fields(card, ['column', *get_card_fields(column.board)], 'after')
    changes = [change for change in changes if change['after'] != 'No'] + describe_source(source)
    record(actor, 'created', card, CARDS_MANAGE, changes,
           added_labels=labels, added_assignees=assignees)
    return card


@transaction.atomic
def update_card(actor, card, values, version=None):
    """Changes the content of a card. With a version, rejects the change if the card has a newer one."""
    begin(actor, CARDS_MANAGE, card)
    require_active(card)
    if version is not None and version != card.version:
        latest = ActivityEntry.objects.filter(object_uuid=card.uuid).first()
        raise ConflictError(
            _('%(name)s changed this card while you were editing it.') % {'name': latest.user_name if latest else _('Someone')},
            card,
        )
    check_card_relations(actor, card.scope_board, values)
    relations = {name: values[name] for name in ('labels', 'assignees') if name in values}
    changes = set_fields(card, {name: value for name, value in values.items() if name not in relations})
    details = {}
    for name, related in relations.items():
        current = set(getattr(card, name).all())
        details[f'added_{name}'] = set(related) - current
        details[f'removed_{name}'] = current - set(related)
        if set(getattr(card, name).all()) != set(related):
            before = display_value(card, name)
            getattr(card, name).set(related)
            changes.append(build_change(card, name, before, display_value(card, name)))
    if changes:
        card.version += 1
        if any(change['field'] == 'decision_request' for change in changes):
            card.decision_key = uuid4()
        card.full_clean()
        card.save()
        record(actor, 'updated', card, CARDS_MANAGE, changes, **details)
    return card


def reschedule_card(actor, card, part, days):
    """Moves the dates of a card by some days: both of them, or only its start or its end."""
    shift = timedelta(days=days)
    start, due = card.start_date, card.due_date
    try:
        if part == 'start':
            values = {'start_date': (start or due) + shift}
        elif part == 'end':
            values = {'due_date': (due or start) + shift}
        else:
            values = {name: value + shift for name, value in (('start_date', start), ('due_date', due)) if value}
    except (OverflowError, TypeError):
        raise ValidationError(_('Select valid dates.'))
    return update_card(actor, card, values)


@transaction.atomic
def move_card(actor, card, column, position=None, before=None):
    begin(actor, CARDS_MANAGE, card)
    require_active(card)
    require_actor_permission(actor, CARDS_MANAGE, column)
    if column.board != card.column.board:
        raise ValidationError({'column': _('Select a column of the same board.')})
    require_active(column)
    siblings = list(active_cards(column))
    if position is not None:
        # The position counts only the cards that appear on the board.
        displayed = [sibling.uuid for sibling in displayed_cards(column) if sibling != card]
        if position < len(displayed):
            before = displayed[position]
        position = None
    position = get_position(siblings, card, position, before)
    if column != card.column:
        from_column = card.column
        changes = set_fields(card, {'column': column})
        card.entered_column_at = timezone.now()
        card.save()
        place(card, siblings, position)
        record(actor, 'moved', card, CARDS_MANAGE, changes, from_column=from_column)
    else:
        previous = [sibling.uuid for sibling in siblings]
        place(card, siblings, position)
        if previous != list(active_cards(column).values_list('uuid', flat=True)):
            record(actor, 'reordered', card, CARDS_MANAGE)
    card.refresh_from_db()
    return card


@transaction.atomic
def sort_cards(actor, column, key):
    """Changes the order of all cards of a column at once."""
    begin(actor, CARDS_MANAGE, column)
    require_active(column)
    previous = list(active_cards(column))
    ordered = sorted(previous, key=key)
    if ordered != previous:
        for index, card in enumerate(ordered):
            Card.objects.filter(uuid=card.uuid).update(position=index)
        record(actor, 'reordered', column, CARDS_MANAGE)


# Archive, for columns and cards

@transaction.atomic
def archive(actor, target):
    begin(actor, target.manage_permission, target)
    if target.archived_at is None:
        target.archived_at = timezone.now()
        target.save()
        record(actor, 'archived', target, target.manage_permission)
    return target


@transaction.atomic
def restore(actor, target, before=None):
    """Returns an item to the end of its list, or to the place before another one that is still there."""
    begin(actor, target.manage_permission, target)
    if target.archived_at is None:
        return target
    if isinstance(target, Card):
        if target.column.archived_at:
            raise ValidationError(_('This card is in an archived column. Restore the column first.'))
        siblings = active_cards(target.column)
    else:
        siblings = active_columns(target.board)
    target.position = next_position(siblings)
    target.archived_at = None
    target.save()
    siblings = list(siblings)
    if before in [sibling.uuid for sibling in siblings]:
        place(target, siblings, get_position(siblings, target, None, before))
    record(actor, 'restored', target, target.manage_permission)
    return target


@transaction.atomic
def delete_archived(actor, target):
    begin(actor, target.manage_permission, target)
    if target.archived_at is None:
        raise ValidationError(_('Archive the item before deleting it.'))
    if isinstance(target, Column):
        for card in target.cards.all():
            record(actor, 'deleted', card, COLUMNS_MANAGE, describe_fields(card, get_card_fields(card.scope_board), 'before'))
        fields = ['name']
    else:
        fields = get_card_fields(target.scope_board)
    record(actor, 'deleted', target, target.manage_permission, describe_fields(target, fields, 'before'))
    target.delete()


# Labels

@transaction.atomic
def save_label(actor, board, label, name, color):
    begin(actor, LABELS_MANAGE, label or board)
    if label is None:
        return save_new(
            actor, Label(tenant=board.tenant, board=board, name=name, color=color), LABELS_MANAGE, ['name', 'color'])
    return save_values(actor, label, LABELS_MANAGE, {'name': name, 'color': color})


@transaction.atomic
def delete_label(actor, label):
    begin(actor, LABELS_MANAGE, label)
    Card.objects.filter(labels=label).update(version=F('version') + 1, updated=timezone.now())
    record(actor, 'deleted', label, LABELS_MANAGE, describe_fields(label, ['name', 'color'], 'before'))
    label.delete()


# Checklists

@transaction.atomic
def create_checklist(actor, card, title):
    begin(actor, CARDS_MANAGE, card)
    require_active(card)
    checklist = Checklist(tenant=card.tenant, card=card, title=title, position=next_position(card.checklists))
    return save_new(actor, checklist, CARDS_MANAGE, ['title'])


@transaction.atomic
def rename_checklist(actor, checklist, title):
    begin(actor, CARDS_MANAGE, checklist)
    require_active(checklist.card)
    return save_values(actor, checklist, CARDS_MANAGE, {'title': title})


@transaction.atomic
def delete_checklist(actor, checklist):
    begin(actor, CARDS_MANAGE, checklist)
    require_active(checklist.card)
    changes = describe_fields(checklist, ['title'], 'before')
    items = ', '.join(checklist.items.values_list('text', flat=True))
    if items:
        changes.append({'field': 'items', 'label': 'Items', 'before': items})
    record(actor, 'deleted', checklist, CARDS_MANAGE, changes)
    checklist.delete()


@transaction.atomic
def create_checklist_item(actor, checklist, text, completed=False):
    begin(actor, CARDS_MANAGE, checklist)
    require_active(checklist.card)
    item = ChecklistItem(
        tenant=checklist.tenant, checklist=checklist, text=text, completed=completed,
        position=next_position(checklist.items),
    )
    return save_new(actor, item, CARDS_MANAGE, ['text'])


@transaction.atomic
def update_checklist_item(actor, item, values):
    begin(actor, CARDS_MANAGE, item)
    require_active(item.checklist.card)
    return save_values(actor, item, CARDS_MANAGE, values)


@transaction.atomic
def delete_checklist_item(actor, item):
    begin(actor, CARDS_MANAGE, item)
    require_active(item.checklist.card)
    record(actor, 'deleted', item, CARDS_MANAGE, describe_fields(item, ['text', 'completed'], 'before'))
    item.delete()


# Comments

@transaction.atomic
def create_comment(actor, card, text):
    begin(actor, COMMENTS_MANAGE, card)
    require_active(card)
    comment = Comment(
        tenant=card.tenant, card=card, author=actor.user, author_name=actor.name,
        author_is_assistant=actor.is_assistant, text=text,
    )
    return save_new(actor, comment, COMMENTS_MANAGE, ['text'])


@transaction.atomic
def answer_decision(actor, card, text, key):
    """Keeps the question and the answer in a comment, and ends the request.

    The key is the one of the request that the person read. An assistant may have replaced it in the meantime, even by
    the same question after changing the card, and an answer such as "yes" must never be recorded for another request.
    """
    begin(actor, CARDS_MANAGE, card)
    if not card.decision_request:
        raise ConflictError(_('This request was already answered or withdrawn.'), card)
    if key != str(card.decision_key):
        raise ConflictError(_('The decision request was replaced while you were answering.'), card)
    if not text:
        raise ValidationError(_('Enter the answer.'))
    comment = create_comment(actor, card, f'> {card.decision_request}\n\n{text}')
    update_card(actor, card, {'decision_request': ''})
    return comment


def can_delete_comment(user, comment):
    return comment.author == user or user_can(user, BOARDS_MANAGE, comment)


@transaction.atomic
def update_comment(actor, comment, text):
    begin(actor, COMMENTS_MANAGE, comment)
    require_active(comment.card)
    if comment.author != actor.user:
        raise ValidationError(_('Only the author can edit a comment.'))
    if comment.text != text:
        comment.edited_at = timezone.now()
    return save_values(actor, comment, COMMENTS_MANAGE, {'text': text})


@transaction.atomic
def delete_comment(actor, comment):
    begin(actor, COMMENTS_MANAGE, comment)
    if not can_delete_comment(actor.user, comment):
        raise ValidationError(_('Only the author or an Admin can delete a comment.'))
    record(actor, 'deleted', comment, COMMENTS_MANAGE, describe_fields(comment, ['text'], 'before'))
    comment.delete()
