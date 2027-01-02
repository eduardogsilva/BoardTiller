"""Plain representations of the objects. They are written field by field so that an internal field, such as the
numeric id, is never exposed by accident."""

from django.db.models import Q
from django.urls import reverse
from django.utils import translation

from activity.sentences import describe
from boards.models import Card, Sprint, TableColumn
from boards.queries import get_columns, with_counts
from boards.tables import get_columns as get_table_columns
from boards.tables import get_summarized_columns, summarize_cells
from core.permissions import ROLE_ORDER
from tenancy.models import Organization, RoleAssignment
from tenancy.services import get_members


def member(user):
    return {'uuid': user.uuid, 'name': str(user), 'kind': user.kind}


def organization(target):
    return {'uuid': target.uuid, 'name': target.name}


def me_integration(integration):
    return {**member(integration.user), 'description': integration.description, 'organizations': []}


def me(assistant):
    shared = {assignment.organization for assignment in assistant.user.role_assignments.select_related('organization')}
    return {
        **member(assistant.user), 'description': assistant.description,
        'organizations': [
            {**organization(place), 'all_boards': place in shared} for place in Organization.objects.filter(
                Q(role_assignments__user=assistant.user) | Q(boards__role_assignments__user=assistant.user)).distinct()
        ],
    }


def label(target):
    return {'uuid': target.uuid, 'name': target.name, 'color': target.color}


def column(target):
    return {
        'uuid': target.uuid, 'name': target.name, 'card_limit': target.card_limit, 'position': target.position,
        'archived': target.archived_at is not None,
    }


def card_summary(request, target):
    """Expects a card loaded with with_counts()."""
    return {
        'uuid': target.uuid, 'title': target.title, 'board_uuid': target.column.board.uuid,
        'column_uuid': target.column.uuid, 'position': target.position, 'start_date': target.start_date,
        'due_date': target.due_date, 'completed': target.completed, 'archived': target.archived_at is not None,
        'entered_column_at': target.entered_column_at, 'type': target.type, 'points': target.points,
        'epic_uuid': target.epic.uuid if target.epic else None,
        'sprint_uuid': target.sprint.uuid if target.sprint else None, 'labels': [label(item) for item in target.labels.all()],
        'assignees': [member(user) for user in target.assignees.all()], 'decision_request': target.decision_request, 'version': target.version,
        'checklist_items_total': target.items_total, 'checklist_items_completed': target.items_completed,
        'comments_total': target.comments_total, 'attachments_total': target.attachments_total,
        'url': request.build_absolute_uri(reverse('card_detail', args=[target.uuid])),
    }


def epic(target):
    return {'uuid': target.uuid, 'name': target.name, 'color': target.color}


def sprint(target):
    return {
        'uuid': target.uuid, 'name': target.name, 'goal': target.goal, 'start_date': target.start_date,
        'end_date': target.end_date, 'status': target.status, 'points_planned': target.points_planned,
        'points_completed': target.points_completed, 'cards_planned': target.cards_planned,
        'cards_completed': target.cards_completed,
    }


def checklist_item(target):
    return {'uuid': target.uuid, 'text': target.text, 'completed': target.completed}


def checklist(target):
    return {'uuid': target.uuid, 'title': target.title, 'items': [checklist_item(item) for item in target.items.all()]}


def attachment(request, target):
    return {
        'uuid': target.uuid, 'name': target.name, 'size': target.size, 'content_type': target.content_type,
        'author_name': target.author_name, 'created': target.created,
        'download_url': request.build_absolute_uri(reverse('api:download_attachment', args=[target.uuid])),
    }


def comment(target):
    return {
        'uuid': target.uuid, 'author': member(target.author) if target.author else None,
        'author_name': target.author_name, 'text': target.text, 'created': target.created,
        'edited_at': target.edited_at,
    }


def table_column(target):
    return {
        'uuid': target.uuid, 'name': target.name, 'type': target.type, 'options': target.options,
        'decimal_places': target.decimal_places, 'symbol': target.symbol, 'summary': target.summary or None,
        'in_row_summary': target.in_row_summary, 'is_hidden': target.is_hidden,
    }


def table(target):
    summaries = target.totals.get('columns', {})
    columns = get_table_columns(target)
    return {
        'uuid': target.uuid, 'card_uuid': target.card.uuid, 'title_column': columns[0].name,
        'show_row_summary': target.show_row_summary, 'columns': [table_column(column) for column in columns],
        'rows_total': target.totals.get('rows', 0),
        'summaries': {column.name: summaries[column.key] for column in columns if column.key in summaries},
        'grand_total': target.totals.get('grand_total') or None,
    }


def table_row(target, columns, row):
    """Values by the name of the column. Empty cells are included, so the reader sees all columns."""
    included = get_summarized_columns(target, columns)
    return {
        'uuid': row.uuid, 'version': row.version,
        'values': {
            column.name: row.values.get(column.key, False if column.type == TableColumn.CHECKBOX else None)
            for column in columns},
        'summary': (summarize_cells(included, [row]) or None) if included else None,
    }


def card(request, target):
    loaded = with_counts(Card.objects.filter(uuid=target.uuid).select_related('column__board')).get()
    return {
        **card_summary(request, loaded), 'description': loaded.description,
        'checklists': [checklist(item) for item in loaded.checklists.prefetch_related('items')],
        'table': table(loaded.table) if hasattr(loaded, 'table') else None,
        'attachments': [attachment(request, item) for item in loaded.attachments.all()],
        'comments': [comment(item) for item in loaded.comments.select_related('author')],
    }


def get_role(user, board):
    if user.is_integration:
        return 'integration'
    roles = RoleAssignment.objects.filter(user=user, board=board) | RoleAssignment.objects.filter(
        user=user, organization=board.organization)
    return max((assignment.role for assignment in roles), key=ROLE_ORDER.index)


def background(target):
    found = getattr(target, 'background', None)
    return {
        'style': found.style, 'color': found.color or None, 'photographer_name': found.photographer_name,
        'photographer_url': found.photographer_url,
    } if found else None


def board_summary(request, target):
    return {
        'uuid': target.uuid, 'name': target.name, 'description': target.description, 'color': target.color,
        'mode': target.mode, 'background': background(target), 'organization': organization(target.organization), 'role': get_role(request.user, target),
        'url': request.build_absolute_uri(reverse('board_detail', args=[target.uuid])),
    }


def board(request, target, **filters):
    columns = []
    user = request.user
    readable = user.integration.get_columns('read') if user.is_integration else None
    for item in get_columns(target, **filters):
        cards = []
        for item_card in item.active_cards if readable is None or item.pk in readable else []:
            item_card.column = item
            cards.append(card_summary(request, item_card))
        columns.append({**column(item), 'cards': cards})
    return {
        **board_summary(request, target), 'assistant_instructions': target.assistant_instructions, 'columns': columns, 'labels': [label(item) for item in target.labels.all()],
        'epics': [epic(item) for item in target.epics.all()],
        'sprints': [sprint(item) for item in target.sprints.exclude(status=Sprint.Status.COMPLETED)],
        'members': [
            {**member(item['user']), 'role': 'owner' if item.get('is_owner') else item['role']}
            for item in get_members(target)
        ],
    }


def change(entry):
    with translation.override('en'):
        summary = f'{entry.user_name} {describe(entry)}'
    return {
        'uuid': entry.uuid, 'created': entry.created, 'author_name': entry.user_name,
        'author_is_assistant': entry.user_is_assistant, 'action': entry.action, 'object_type': entry.object_type,
        'object_uuid': entry.object_uuid, 'object_name': entry.object_name, 'card_uuid': entry.card_uuid,
        'board_uuid': entry.board_uuid, 'board_name': entry.board_name, 'summary': summary, 'changes': entry.changes,
    }
