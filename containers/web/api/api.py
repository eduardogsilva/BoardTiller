"""REST API. Each endpoint reads the request, calls the same service functions as the interface and returns JSON."""

import binascii
from base64 import b64decode
from datetime import datetime, timedelta
from hashlib import sha256
from typing import Literal
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.core.files.base import ContentFile
from django.http import Http404
from django.utils import timezone
from ninja import File, NinjaAPI, Query, UploadedFile
from ninja.errors import AuthenticationError
from ninja.errors import ValidationError as RequestValidationError

from activity.models import ActivityEntry
from api import schemas, serializers
from api.auth import ApiKeyAuth
from api.limits import LimitError
from api.models import IdempotentRequest
from boards import attachments, copying, scrum, services, tables
from boards.forms import DueFilter
from boards.models import (
    Attachment, Board, Card, Checklist, ChecklistItem, Column, Comment, Epic, Label, Sprint, Table, TableColumn,
    TableRow,
)
from boards.queries import filter_cards, with_counts
from boards.views import send_attachment
from core.exceptions import ConflictError
from core.permissions import INTEGRATIONS_MANAGE, MEMBERS_MANAGE
from integrations.models import Integration
from tenancy.models import Organization
from tenancy.services import get_assignable_users, get_board_users

CHANGES_PAGE_SIZE = 100
CARDS_PAGE_SIZE = 100
TABLE_PAGE_SIZE = 200
# Attachments returned as text, to assistants that cannot download files.
TEXT_BYTES = 200_000
# Changes appear in the log only when their transaction ends, so the newest seconds wait for the next query.
CHANGES_DELAY = timedelta(seconds=2)

DueOption = Literal[DueFilter.OVERDUE, DueFilter.WEEK, DueFilter.NONE]

api = NinjaAPI(
    title='BoardTiller API', version='1', urls_namespace='api', auth=ApiKeyAuth(),
    # The interactive page of the library loads files from a CDN.
    docs_url=None,
    description='Work on boards as a member of the team. Send the API key in the header: Authorization: Bearer KEY. '
                'Read the guide at /api/v1/guide.md first.',
)
ERRORS = {code: schemas.ErrorOut for code in (401, 403, 404, 409, 422, 429)}


# Errors

def error(request, status, code, message, fields=None):
    return api.create_response(
        request, {'code': code, 'message': str(message), 'fields': fields or {}}, status=status)


@api.exception_handler(AuthenticationError)
def handle_authentication(request, exception):
    return error(request, 401, 'invalid_key', 'The API key is missing, invalid, expired or revoked.')


@api.exception_handler(LimitError)
def handle_limit(request, exception):
    response = error(request, 429, 'too_many_requests', exception)
    response['Retry-After'] = exception.seconds
    return response


@api.exception_handler(Http404)
def handle_not_found(request, exception):
    return error(request, 404, 'not_found', 'The item does not exist or you do not have access to it.')


@api.exception_handler(PermissionDenied)
def handle_permission(request, exception):
    default = ('The permissions of this key do not allow this action.' if hasattr(request, 'integration')
               else 'Your role does not allow this action.')
    return error(request, 403, 'forbidden', str(exception) or default)


@api.exception_handler(ConflictError)
def handle_conflict(request, exception):
    return error(
        request, 409, 'version_conflict', f'{exception.message} Read it again and repeat the change if it still '
        f'applies. Current version: {exception.current.version}.')


@api.exception_handler(ValidationError)
def handle_validation(request, exception):
    fields = exception.message_dict if hasattr(exception, 'error_dict') else {}
    return error(request, 422, 'invalid', ' '.join(exception.messages), fields)


@api.exception_handler(RequestValidationError)
def handle_request_validation(request, exception):
    fields = {}
    for item in exception.errors:
        message = 'Unknown field.' if item['type'] == 'extra_forbidden' else item['msg']
        fields.setdefault(str(item['loc'][-1]), []).append(message)
    return error(request, 422, 'invalid', 'The request has invalid values.', fields)


# Helpers

def get_or_404(request, model, uuid):
    return model.objects.get_accessible_or_404(request.user, uuid=uuid)


def select_related_objects(queryset, uuids, field):
    found = list(queryset.filter(uuid__in=uuids))
    if len(found) != len(set(uuids)):
        raise ValidationError({field: 'One or more items do not exist in this board.'})
    return found


def get_card_values(board, payload):
    values = payload.dict(exclude_unset=True)
    if 'labels' in values:
        values['labels'] = select_related_objects(Label.objects.filter(board=board), values['labels'], 'labels')
    if 'assignees' in values:
        users = {user.uuid: user for user in get_assignable_users(board)}
        if not set(values['assignees']) <= set(users):
            raise ValidationError({'assignees': 'One or more items are not members of this board.'})
        values['assignees'] = [users[uuid] for uuid in set(values['assignees'])]
    for name, model in (('epic', Epic), ('sprint', Sprint)):
        if values.get(name):
            values[name] = select_related_objects(model.objects.filter(board=board), [values[name]], name)[0]
    return values


@transaction.atomic
def create_once(request, model, create, returns_list=False):
    """Runs a creation. With an Idempotency-Key, a repeated request returns what was created the first time.

    Calls of MCP tools and files bring their key and content in request.tool_call.
    """
    if hasattr(request, 'tool_call'):
        key, content = request.tool_call
    else:
        key = request.headers.get('Idempotency-Key', '')
        content = f'{request.method} {request.path}\n'.encode() + request.body
    if not key:
        return create()
    if len(key) > 100:
        raise ValidationError('The Idempotency-Key must have at most 100 characters.')
    if isinstance(request.auth, Integration):
        sender, tenant = {'integration': request.auth}, request.auth.tenant
    else:
        sender, tenant = {'assistant': request.auth.assistant}, request.auth.assistant.tenant
    fingerprint = sha256(content).hexdigest()
    saved, is_new = IdempotentRequest.objects.get_or_create(
        **sender, key=key, defaults={'tenant': tenant, 'fingerprint': fingerprint})
    if not is_new:
        if saved.fingerprint != fingerprint:
            raise ValidationError('This Idempotency-Key was already used with a different request.')
        if model is Card and request.user.is_integration:
            # It may not have access to read what it created.
            return Card(uuid=UUID(saved.object_uuids[0]))
        found = [get_or_404(request, model, uuid) for uuid in saved.object_uuids]
        return found if returns_list else found[0]
    created = create()
    saved.object_uuids = [str(item.uuid) for item in (created if returns_list else [created])]
    saved.save()
    return created


def respond_with_card(request, card, status=200):
    """An integration without access to read the column of the card receives only the identifier."""
    if not request.user.is_integration:
        return status, serializers.card(request, card)
    found = Card.objects.accessible_by(request.user).filter(uuid=card.uuid).first()
    content = serializers.card(request, found) if found else {'uuid': card.uuid}
    return api.create_response(request, content, status=status)


# Identity

@api.get('/me', response={200: schemas.MeOut, **ERRORS}, tags=['Identity'], summary='Your identity')
def get_me(request):
    if isinstance(request.auth, Integration):
        return serializers.me_integration(request.auth)
    return serializers.me(request.auth.assistant)


@api.get('/me/cards', response={200: schemas.CardListOut, **ERRORS}, tags=['Identity'],
         summary='Cards assigned to you')
def list_my_cards(request, include_completed: bool = False, offset: int = Query(0, ge=0)):
    cards = Card.objects.filter(assignees=request.user)
    if not include_completed:
        cards = cards.filter(completed=False)
    return list_cards(request, cards, offset)


def list_cards(request, cards, offset):
    cards = cards.filter(
        uuid__in=Card.objects.accessible_by(request.user).values('uuid'), archived_at=None, column__archived_at=None,
    ).order_by('due_date', 'created')
    page = with_counts(cards).select_related('column__board')[offset:offset + CARDS_PAGE_SIZE]
    return {'total': cards.count(), 'cards': [serializers.card_summary(request, card) for card in page]}


@api.get('/organizations', response={200: list[schemas.OrganizationOut], **ERRORS}, tags=['Identity'],
         summary='Organizations where you have a role for all boards')
def list_organizations(request):
    return [serializers.organization(item) for item in Organization.objects.accessible_by(request.user)]


@api.get('/changes', response={200: schemas.ChangeListOut, **ERRORS}, tags=['Identity'],
         summary='Changes in your boards since a date')
def list_changes(request, since: datetime, board: UUID = None, include_own: bool = False):
    if timezone.is_naive(since):
        raise ValidationError({'since': 'Include the time zone. Example: 2027-01-15T12:00:00Z.'})
    until = max(since, timezone.now() - CHANGES_DELAY)
    boards = Board.objects.accessible_by(request.user)
    if board:
        boards = boards.filter(uuid=get_or_404(request, Board, board).uuid)
    entries = ActivityEntry.objects.filter(
        board_uuid__in=boards.values('uuid'), created__gt=since, created__lte=until,
    ).exclude(permission__in=[MEMBERS_MANAGE, INTEGRATIONS_MANAGE]).select_related('organization').order_by('created')
    if not include_own:
        entries = entries.exclude(user=request.user)
    page = list(entries[:CHANGES_PAGE_SIZE + 1])
    has_more = len(page) > CHANGES_PAGE_SIZE
    page = page[:CHANGES_PAGE_SIZE]
    return {
        'changes': [serializers.change(entry) for entry in page], 'has_more': has_more,
        'next_since': page[-1].created if has_more else until,
    }


# Boards

@api.get('/boards', response={200: list[schemas.BoardSummaryOut], **ERRORS}, tags=['Boards'], summary='Your boards')
def list_boards(request):
    boards = Board.objects.accessible_by(request.user).select_related('organization', 'background')
    return [serializers.board_summary(request, board) for board in boards]


@api.post('/boards', response={201: schemas.BoardOut, **ERRORS}, tags=['Boards'], summary='Create a board')
def create_board(request, payload: schemas.BoardIn):
    organization = get_or_404(request, Organization, payload.organization)
    board = create_once(request, Board, lambda: services.create_board(
        request.actor, organization, payload.name, payload.description, payload.color))
    return 201, serializers.board(request, board)


@api.post('/boards/{uuid}/duplicate', response={201: schemas.BoardOut, **ERRORS}, tags=['Boards'],
          summary='Create a board with the columns, labels, appearance and functions of another')
def duplicate_board(request, uuid: UUID, payload: schemas.BoardDuplicateIn):
    source = get_or_404(request, Board, uuid)
    values = payload.dict(exclude_unset=True)
    if 'organization' in values:
        values['organization'] = get_or_404(request, Organization, values['organization'])
    board = create_once(request, Board, lambda: copying.duplicate_board(request.actor, source, **values))
    return 201, serializers.board(request, board)


@api.get('/boards/{uuid}', response={200: schemas.BoardOut, **ERRORS}, tags=['Boards'],
         summary='A board with its columns, cards, labels and members')
def get_board(request, uuid: UUID, search: str = '', label: UUID = None, assignee: UUID = None,
              due: DueOption = None, epic: UUID = None):
    board = get_or_404(request, Board, uuid)
    filters = {'search': search, 'due': due or ''}
    if label:
        filters['label'] = select_related_objects(Label.objects.filter(board=board), [label], 'label')[0]
    if epic:
        filters['epic'] = select_related_objects(board.epics.all(), [epic], 'epic')[0]
    if assignee:
        users = {user.uuid: user for user in get_board_users(board)}
        if assignee not in users:
            raise ValidationError({'assignee': 'Not a member of this board.'})
        filters['assignee'] = users[assignee]
    return serializers.board(request, board, **filters)


@api.patch('/boards/{uuid}', response={200: schemas.BoardOut, **ERRORS}, tags=['Boards'], summary='Edit a board')
def update_board(request, uuid: UUID, payload: schemas.BoardPatch):
    board = get_or_404(request, Board, uuid)
    services.update_board(request.actor, board, payload.dict(exclude_unset=True))
    return serializers.board(request, board)


@api.get('/boards/{uuid}/archived', response={200: schemas.ArchivedOut, **ERRORS}, tags=['Boards'],
         summary='Archived columns and cards')
def list_archived(request, uuid: UUID):
    board = get_or_404(request, Board, uuid)
    cards = with_counts(Card.objects.filter(column__board=board).exclude(archived_at=None)).select_related(
        'column__board')
    return {
        'columns': [serializers.column(item) for item in board.columns.exclude(archived_at=None)],
        'cards': [serializers.card_summary(request, card) for card in cards],
    }


# Columns

@api.post('/boards/{uuid}/columns', response={201: schemas.ColumnOut, **ERRORS}, tags=['Columns'],
          summary='Add a column at the end')
def create_column(request, uuid: UUID, payload: schemas.ColumnIn):
    board = get_or_404(request, Board, uuid)
    column = create_once(request, Column, lambda: services.create_column(
        request.actor, board, payload.name, payload.card_limit))
    return 201, serializers.column(column)


@api.post('/columns/{uuid}/duplicate', response={201: schemas.ColumnOut, **ERRORS}, tags=['Columns'],
          summary='Copy a column and its cards')
def duplicate_column(request, uuid: UUID):
    source = get_or_404(request, Column, uuid)
    return 201, serializers.column(create_once(
        request, Column, lambda: copying.duplicate_column(request.actor, source)))


@api.patch('/columns/{uuid}', response={200: schemas.ColumnOut, **ERRORS}, tags=['Columns'],
           summary='Edit a column')
def update_column(request, uuid: UUID, payload: schemas.ColumnPatch):
    return serializers.column(services.update_column(
        request.actor, get_or_404(request, Column, uuid), payload.dict(exclude_unset=True)))


@api.post('/columns/{uuid}/move', response={200: schemas.ColumnOut, **ERRORS}, tags=['Columns'],
          summary='Move a column')
def move_column(request, uuid: UUID, payload: schemas.ColumnMoveIn):
    column = services.move_column(request.actor, get_or_404(request, Column, uuid), position=payload.position)
    return serializers.column(column)


@api.post('/columns/{uuid}/archive', response={200: schemas.ColumnOut, **ERRORS}, tags=['Columns'],
          summary='Archive a column and hide its cards')
def archive_column(request, uuid: UUID):
    return serializers.column(services.archive(request.actor, get_or_404(request, Column, uuid)))


@api.post('/columns/{uuid}/restore', response={200: schemas.ColumnOut, **ERRORS}, tags=['Columns'],
          summary='Restore an archived column')
def restore_column(request, uuid: UUID):
    return serializers.column(services.restore(request.actor, get_or_404(request, Column, uuid)))


@api.delete('/columns/{uuid}', response={204: None, **ERRORS}, tags=['Columns'],
            summary='Permanently delete an archived column and its cards')
def delete_column(request, uuid: UUID):
    services.delete_archived(request.actor, get_or_404(request, Column, uuid))
    return 204, None


# Scrum mode

@api.get('/boards/{uuid}/backlog', response={200: schemas.BacklogOut, **ERRORS}, tags=['Scrum'],
         summary='Cards of the backlog or of a sprint, by priority')
def get_backlog(request, uuid: UUID, sprint: UUID = None, offset: int = Query(0, ge=0)):
    board = get_or_404(request, Board, uuid)
    found = select_related_objects(board.sprints.all(), [sprint], 'sprint')[0] if sprint else None
    cards = scrum.get_plan_cards(board, found)
    page = with_counts(cards).select_related('column__board')[offset:offset + CARDS_PAGE_SIZE]
    return {'total': cards.count(), 'cards': [serializers.card_summary(request, card) for card in page]}


@api.post('/cards/{uuid}/duplicate', response={201: schemas.CardOut, **ERRORS}, tags=['Cards'],
          summary='Copy a card, just below the original')
def duplicate_card(request, uuid: UUID):
    source = get_or_404(request, Card, uuid)
    return 201, serializers.card(request, create_once(
        request, Card, lambda: copying.duplicate_card(request.actor, source)))


@api.post('/cards/{uuid}/plan', response={200: schemas.CardOut, **ERRORS}, tags=['Scrum'],
          summary='Move a card to a sprint or to the backlog, and set its priority')
def plan_card(request, uuid: UUID, payload: schemas.CardPlanIn):
    card = get_or_404(request, Card, uuid)
    sprint = get_or_404(request, Sprint, payload.sprint) if payload.sprint else None
    return serializers.card(request, scrum.plan_card(request.actor, card, sprint, position=payload.position))


@api.post('/boards/{uuid}/epics', response={201: schemas.EpicOut, **ERRORS}, tags=['Scrum'], summary='Create an epic')
def create_epic(request, uuid: UUID, payload: schemas.EpicIn):
    board = get_or_404(request, Board, uuid)
    epic = create_once(request, Epic, lambda: scrum.save_epic(
        request.actor, board, None, payload.name, payload.color))
    return 201, serializers.epic(epic)


@api.patch('/epics/{uuid}', response={200: schemas.EpicOut, **ERRORS}, tags=['Scrum'], summary='Edit an epic')
def update_epic(request, uuid: UUID, payload: schemas.EpicPatch):
    epic = get_or_404(request, Epic, uuid)
    values = {'name': epic.name, 'color': epic.color, **payload.dict(exclude_unset=True)}
    return serializers.epic(scrum.save_epic(request.actor, epic.board, epic, **values))


@api.delete('/epics/{uuid}', response={204: None, **ERRORS}, tags=['Scrum'],
            summary='Permanently delete an epic and keep its cards')
def delete_epic(request, uuid: UUID):
    scrum.delete_epic(request.actor, get_or_404(request, Epic, uuid))
    return 204, None


@api.post('/boards/{uuid}/sprints', response={201: schemas.SprintOut, **ERRORS}, tags=['Scrum'],
          summary='Plan a sprint')
def create_sprint(request, uuid: UUID, payload: schemas.SprintIn):
    board = get_or_404(request, Board, uuid)
    sprint = create_once(request, Sprint, lambda: scrum.create_sprint(request.actor, board, **payload.dict()))
    return 201, serializers.sprint(sprint)


@api.patch('/sprints/{uuid}', response={200: schemas.SprintOut, **ERRORS}, tags=['Scrum'], summary='Edit a sprint')
def update_sprint(request, uuid: UUID, payload: schemas.SprintPatch):
    return serializers.sprint(scrum.update_sprint(
        request.actor, get_or_404(request, Sprint, uuid), payload.dict(exclude_unset=True)))


@api.post('/sprints/{uuid}/start', response={200: schemas.SprintOut, **ERRORS}, tags=['Scrum'],
          summary='Start a planned sprint')
def start_sprint(request, uuid: UUID):
    return serializers.sprint(scrum.start_sprint(request.actor, get_or_404(request, Sprint, uuid)))


@api.post('/sprints/{uuid}/complete', response={200: schemas.SprintOut, **ERRORS}, tags=['Scrum'],
          summary='Complete the active sprint')
def complete_sprint(request, uuid: UUID, payload: schemas.SprintCompleteIn):
    target = get_or_404(request, Sprint, payload.target) if payload.target else None
    return serializers.sprint(scrum.complete_sprint(request.actor, get_or_404(request, Sprint, uuid), target))


@api.delete('/sprints/{uuid}', response={204: None, **ERRORS}, tags=['Scrum'],
            summary='Permanently delete a planned sprint and return its cards to the backlog')
def delete_sprint(request, uuid: UUID):
    scrum.delete_sprint(request.actor, get_or_404(request, Sprint, uuid))
    return 204, None


# Labels

@api.post('/boards/{uuid}/labels', response={201: schemas.LabelOut, **ERRORS}, tags=['Labels'],
          summary='Add a label to a board')
def create_label(request, uuid: UUID, payload: schemas.LabelIn):
    board = get_or_404(request, Board, uuid)
    label = create_once(request, Label, lambda: services.save_label(
        request.actor, board, None, payload.name, payload.color))
    return 201, serializers.label(label)


@api.patch('/labels/{uuid}', response={200: schemas.LabelOut, **ERRORS}, tags=['Labels'], summary='Edit a label')
def update_label(request, uuid: UUID, payload: schemas.LabelPatch):
    label = get_or_404(request, Label, uuid)
    values = {'name': label.name, 'color': label.color, **payload.dict(exclude_unset=True)}
    return serializers.label(services.save_label(request.actor, label.board, label, **values))


@api.delete('/labels/{uuid}', response={204: None, **ERRORS}, tags=['Labels'],
            summary='Permanently delete a label')
def delete_label(request, uuid: UUID):
    services.delete_label(request.actor, get_or_404(request, Label, uuid))
    return 204, None


# Cards

@api.get('/cards', response={200: schemas.CardListOut, **ERRORS}, tags=['Cards'],
         summary='Search cards in all your boards')
def search_cards(request, search: str = '', due: DueOption = None, offset: int = Query(0, ge=0)):
    return list_cards(request, filter_cards(Card.objects.all(), search=search, due=due or ''), offset)


@api.post('/columns/{uuid}/cards', response={201: schemas.CardOut, **ERRORS}, tags=['Cards'],
          summary='Create a card in a column')
def create_card(request, uuid: UUID, payload: schemas.CardIn):
    column = get_or_404(request, Column, uuid)
    card = create_once(request, Card, lambda: services.create_card(
        request.actor, column, **get_card_values(column.board, payload)))
    return respond_with_card(request, card, 201)


@api.get('/cards/{uuid}', response={200: schemas.CardOut, **ERRORS}, tags=['Cards'],
         summary='A card with its checklists and comments')
def get_card(request, uuid: UUID):
    return serializers.card(request, get_or_404(request, Card, uuid))


@api.patch('/cards/{uuid}', response={200: schemas.CardOut, **ERRORS}, tags=['Cards'], summary='Edit a card')
def update_card(request, uuid: UUID, payload: schemas.CardPatch):
    card = get_or_404(request, Card, uuid)
    values = get_card_values(card.scope_board, payload)
    version = values.pop('version')
    return serializers.card(request, services.update_card(request.actor, card, values, version))


@api.post('/cards/{uuid}/move', response={200: schemas.CardOut, **ERRORS}, tags=['Cards'],
          summary='Move a card to a column or position of the same board')
def move_card(request, uuid: UUID, payload: schemas.CardMoveIn):
    card = get_or_404(request, Card, uuid)
    column = get_or_404(request, Column, payload.column)
    return respond_with_card(request, services.move_card(request.actor, card, column, position=payload.position))


@api.post('/cards/{uuid}/archive', response={200: schemas.CardOut, **ERRORS}, tags=['Cards'],
          summary='Archive a card')
def archive_card(request, uuid: UUID):
    return serializers.card(request, services.archive(request.actor, get_or_404(request, Card, uuid)))


@api.post('/cards/{uuid}/restore', response={200: schemas.CardOut, **ERRORS}, tags=['Cards'],
          summary='Restore an archived card')
def restore_card(request, uuid: UUID):
    return serializers.card(request, services.restore(request.actor, get_or_404(request, Card, uuid)))


@api.delete('/cards/{uuid}', response={204: None, **ERRORS}, tags=['Cards'],
            summary='Permanently delete an archived card')
def delete_card(request, uuid: UUID):
    services.delete_archived(request.actor, get_or_404(request, Card, uuid))
    return 204, None


# Checklists

@api.post('/cards/{uuid}/checklists', response={201: schemas.ChecklistOut, **ERRORS}, tags=['Checklists'],
          summary='Add a checklist to a card')
def create_checklist(request, uuid: UUID, payload: schemas.ChecklistIn):
    card = get_or_404(request, Card, uuid)

    def create():
        checklist = services.create_checklist(request.actor, card, payload.title)
        for text in payload.items:
            services.create_checklist_item(request.actor, checklist, text)
        return checklist

    return 201, serializers.checklist(create_once(request, Checklist, create))


@api.patch('/checklists/{uuid}', response={200: schemas.ChecklistOut, **ERRORS}, tags=['Checklists'],
           summary='Rename a checklist')
def update_checklist(request, uuid: UUID, payload: schemas.ChecklistPatch):
    checklist = get_or_404(request, Checklist, uuid)
    return serializers.checklist(services.rename_checklist(request.actor, checklist, payload.title))


@api.delete('/checklists/{uuid}', response={204: None, **ERRORS}, tags=['Checklists'],
            summary='Permanently delete a checklist')
def delete_checklist(request, uuid: UUID):
    services.delete_checklist(request.actor, get_or_404(request, Checklist, uuid))
    return 204, None


@api.post('/checklists/{uuid}/items', response={201: schemas.ChecklistItemOut, **ERRORS}, tags=['Checklists'],
          summary='Add an item to a checklist')
def create_checklist_item(request, uuid: UUID, payload: schemas.ChecklistItemIn):
    checklist = get_or_404(request, Checklist, uuid)
    item = create_once(request, ChecklistItem, lambda: services.create_checklist_item(
        request.actor, checklist, payload.text, payload.completed))
    return 201, serializers.checklist_item(item)


@api.patch('/checklist-items/{uuid}', response={200: schemas.ChecklistItemOut, **ERRORS}, tags=['Checklists'],
           summary='Edit, complete or reopen a checklist item')
def update_checklist_item(request, uuid: UUID, payload: schemas.ChecklistItemPatch):
    item = get_or_404(request, ChecklistItem, uuid)
    return serializers.checklist_item(
        services.update_checklist_item(request.actor, item, payload.dict(exclude_unset=True)))


@api.delete('/checklist-items/{uuid}', response={204: None, **ERRORS}, tags=['Checklists'],
            summary='Permanently delete a checklist item')
def delete_checklist_item(request, uuid: UUID):
    services.delete_checklist_item(request.actor, get_or_404(request, ChecklistItem, uuid))
    return 204, None


# Tables

@api.get('/cards/{uuid}/table', response={200: schemas.TableWithRowsOut, **ERRORS}, tags=['Tables'],
         summary='The table of a card, with its rows')
def get_table(request, uuid: UUID, offset: int = Query(0, ge=0)):
    card = get_or_404(request, Card, uuid)
    table = Table.objects.accessible_by(request.user).filter(card=card).first()
    if table is None:
        raise Http404
    columns = tables.get_columns(table)
    rows = table.rows.all()[offset:offset + TABLE_PAGE_SIZE]
    return {**serializers.table(table), 'rows': [serializers.table_row(table, columns, row) for row in rows]}


@api.post('/cards/{uuid}/table', response={201: schemas.TableOut, **ERRORS}, tags=['Tables'],
          summary='Add a table to a card that does not have one')
def create_table(request, uuid: UUID, payload: schemas.TableIn):
    card = get_or_404(request, Card, uuid)
    return 201, serializers.table(create_once(request, Table, lambda: tables.create_table(
        request.actor, card, **payload.dict(exclude_unset=True))))


@api.patch('/tables/{uuid}', response={200: schemas.TableOut, **ERRORS}, tags=['Tables'],
           summary='Change the options of a table')
def update_table(request, uuid: UUID, payload: schemas.TablePatch):
    table = get_or_404(request, Table, uuid)
    values = payload.dict(exclude_unset=True)
    if 'title_column' in values:
        values['title_column'] = tables.find_column(table.columns.all(), values['title_column'])
    return serializers.table(tables.update_table(request.actor, table, values))


@api.delete('/tables/{uuid}', response={204: None, **ERRORS}, tags=['Tables'],
            summary='Permanently delete a table, with its rows')
def delete_table(request, uuid: UUID):
    tables.delete_table(request.actor, get_or_404(request, Table, uuid))
    return 204, None


@api.post('/tables/{uuid}/columns', response={201: schemas.TableColumnOut, **ERRORS}, tags=['Tables'],
          summary='Add a column to a table')
def create_table_column(request, uuid: UUID, payload: schemas.TableColumnIn):
    table = get_or_404(request, Table, uuid)
    return 201, serializers.table_column(create_once(request, TableColumn, lambda: tables.create_column(
        request.actor, table, payload.dict(exclude_unset=True))))


@api.patch('/table-columns/{uuid}', response={200: schemas.TableColumnOut, **ERRORS}, tags=['Tables'],
           summary='Edit or move a column of a table')
def update_table_column(request, uuid: UUID, payload: schemas.TableColumnPatch):
    column = get_or_404(request, TableColumn, uuid)
    values = payload.dict(exclude_unset=True)
    position = values.pop('position', None)
    with transaction.atomic():
        if values:
            tables.update_column(request.actor, column, values)
        if position is not None:
            tables.move_column(request.actor, column, position)
    return serializers.table_column(get_or_404(request, TableColumn, uuid))


@api.delete('/table-columns/{uuid}', response={204: None, **ERRORS}, tags=['Tables'],
            summary='Permanently delete a column of a table, with its values')
def delete_table_column(request, uuid: UUID):
    tables.delete_column(request.actor, get_or_404(request, TableColumn, uuid))
    return 204, None


@api.post('/tables/{uuid}/rows', response={201: schemas.TableRowsOut, **ERRORS}, tags=['Tables'],
          summary='Add up to 100 rows to a table. If one is invalid, none is added')
def create_table_rows(request, uuid: UUID, payload: schemas.TableRowsIn):
    table = get_or_404(request, Table, uuid)
    rows = create_once(
        request, TableRow, lambda: tables.create_rows(request.actor, table, payload.rows), returns_list=True)
    table.refresh_from_db()
    columns = tables.get_columns(table)
    return 201, {
        'rows': [serializers.table_row(table, columns, row) for row in rows], 'table': serializers.table(table)}


@api.patch('/table-rows/{uuid}', response={200: schemas.TableRowOut, **ERRORS}, tags=['Tables'],
           summary='Change cells of a row')
def update_table_row(request, uuid: UUID, payload: schemas.TableRowPatch):
    row = tables.update_row(request.actor, get_or_404(request, TableRow, uuid), payload.values, payload.version)
    return serializers.table_row(row.table, tables.get_columns(row.table), row)


@api.delete('/table-rows/{uuid}', response={204: None, **ERRORS}, tags=['Tables'],
            summary='Permanently delete a row')
def delete_table_row(request, uuid: UUID):
    tables.delete_row(request.actor, get_or_404(request, TableRow, uuid))
    return 204, None


# Attachments

@api.post('/cards/{uuid}/attachments', response={201: schemas.AttachmentOut, **ERRORS}, tags=['Attachments'],
          summary='Attach a file to a card, sent as multipart/form-data')
def upload_attachment(request, uuid: UUID, file: UploadedFile = File(None)):
    card = get_or_404(request, Card, uuid)
    if file is None:
        raise ValidationError(attachments.get_too_large_message() if hasattr(request, 'upload_too_large')
                              else 'Send the file in a form field named file.')
    digest = sha256(f'{request.path}\n{file.name}\n'.encode())
    for chunk in file.chunks():
        digest.update(chunk)
    # The body of the request is no longer available after reading its files.
    request.tool_call = (request.headers.get('Idempotency-Key', ''), digest.digest())
    created = create_once(request, Attachment, lambda: attachments.create_attachment(request.actor, card, file))
    return 201, serializers.attachment(request, created)


@api.post('/cards/{uuid}/attachments/base64', response={201: schemas.AttachmentOut, **ERRORS}, tags=['Attachments'],
          summary='Attach a small file to a card, sent as JSON')
def create_attachment(request, uuid: UUID, payload: schemas.AttachmentIn):
    card = get_or_404(request, Card, uuid)
    try:
        file = ContentFile(b64decode(payload.content_base64, validate=True), name='file')
    except (binascii.Error, ValueError):
        raise ValidationError({'content_base64': 'The content is not valid Base64.'})
    if not attachments.clean_name(payload.name):
        raise ValidationError({'name': 'Enter the name of the file.'})
    created = create_once(request, Attachment, lambda: attachments.create_attachment(
        request.actor, card, file, payload.name))
    return 201, serializers.attachment(request, created)


@api.get('/attachments/{uuid}/content', tags=['Attachments'], url_name='download_attachment',
         summary='Download an attachment')
def download_attachment(request, uuid: UUID):
    attachment = get_or_404(request, Attachment, uuid)
    return send_attachment(attachment, attachment.file_path, attachment.content_type, True)


@api.get('/attachments/{uuid}/text', response={200: schemas.AttachmentTextOut, **ERRORS}, tags=['Attachments'],
         summary='The content of a text attachment')
def read_attachment(request, uuid: UUID):
    attachment = get_or_404(request, Attachment, uuid)
    try:
        with attachment.file_path.open('rb') as file:
            content = file.read(TEXT_BYTES)
    except FileNotFoundError:
        raise Http404
    is_complete = attachment.size <= TEXT_BYTES
    try:
        # The limit may divide the last character.
        text = content.decode('utf-8', errors='strict' if is_complete else 'ignore')
    except UnicodeDecodeError:
        text = '\0'
    if '\0' in text:
        raise ValidationError('This attachment is not a UTF-8 text file.')
    return {'name': attachment.name, 'text': text, 'is_complete': is_complete}


@api.delete('/attachments/{uuid}', response={204: None, **ERRORS}, tags=['Attachments'],
            summary='Permanently delete an attachment')
def delete_attachment(request, uuid: UUID):
    attachments.delete_attachment(request.actor, get_or_404(request, Attachment, uuid))
    return 204, None


# Comments

@api.post('/cards/{uuid}/comments', response={201: schemas.CommentOut, **ERRORS}, tags=['Comments'],
          summary='Comment on a card')
def create_comment(request, uuid: UUID, payload: schemas.CommentIn):
    card = get_or_404(request, Card, uuid)
    comment = create_once(request, Comment, lambda: services.create_comment(request.actor, card, payload.text))
    return 201, serializers.comment(comment)


@api.patch('/comments/{uuid}', response={200: schemas.CommentOut, **ERRORS}, tags=['Comments'],
           summary='Edit your comment')
def update_comment(request, uuid: UUID, payload: schemas.CommentIn):
    comment = get_or_404(request, Comment, uuid)
    return serializers.comment(services.update_comment(request.actor, comment, payload.text))


@api.delete('/comments/{uuid}', response={204: None, **ERRORS}, tags=['Comments'],
            summary='Permanently delete your comment')
def delete_comment(request, uuid: UUID):
    services.delete_comment(request.actor, get_or_404(request, Comment, uuid))
    return 204, None
