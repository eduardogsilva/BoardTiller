from datetime import date, datetime
from typing import Literal
from uuid import UUID

from ninja import Field, Schema

from boards.models import BoardBackground
from core.colors import COLOR_CHOICES

Color = Literal[tuple(value for value, label in COLOR_CHOICES)]
Role = Literal['owner', 'admin', 'editor', 'read_only']


class ErrorOut(Schema):
    code: str
    message: str
    fields: dict[str, list[str]] = Field({}, description='Messages by field, for invalid values.')


class MemberOut(Schema):
    uuid: UUID
    name: str
    kind: Literal['person', 'assistant']


class BoardMemberOut(MemberOut):
    role: Role


class OrganizationOut(Schema):
    uuid: UUID
    name: str


class PlaceOut(OrganizationOut):
    all_boards: bool


class MeOut(MemberOut):
    description: str
    organizations: list[PlaceOut]


class LabelOut(Schema):
    uuid: UUID
    name: str
    color: Color


class ColumnOut(Schema):
    uuid: UUID
    name: str
    position: int
    archived: bool


class CardSummaryOut(Schema):
    uuid: UUID
    title: str
    board_uuid: UUID
    column_uuid: UUID
    position: int
    start_date: date | None
    due_date: date | None
    completed: bool
    archived: bool
    labels: list[LabelOut]
    assignees: list[MemberOut]
    version: int = Field(description='Send this value when updating the card.')
    checklist_items_total: int
    checklist_items_completed: int
    comments_total: int
    url: str


class ChecklistItemOut(Schema):
    uuid: UUID
    text: str
    completed: bool


class ChecklistOut(Schema):
    uuid: UUID
    title: str
    items: list[ChecklistItemOut]


class CommentOut(Schema):
    uuid: UUID
    author: MemberOut | None = Field(description='Empty if the author no longer exists.')
    author_name: str
    text: str
    created: datetime
    edited_at: datetime | None


class CardOut(CardSummaryOut):
    description: str
    checklists: list[ChecklistOut]
    comments: list[CommentOut]


class BackgroundOut(Schema):
    style: Literal[tuple(value for value, label in BoardBackground.STYLE_CHOICES)]
    color: Color | None = Field(description='Only for the solid style.')
    photographer_name: str = Field(description='Only for the photo style. Photos are from Unsplash.')
    photographer_url: str


class BoardSummaryOut(Schema):
    uuid: UUID
    name: str
    description: str
    color: Color
    background: BackgroundOut | None = Field(description='Chosen by people in the interface. Read only.')
    organization: OrganizationOut
    role: Role = Field(description='What you can do in this board.')
    url: str


class BoardColumnOut(ColumnOut):
    cards: list[CardSummaryOut]


class BoardOut(BoardSummaryOut):
    columns: list[BoardColumnOut]
    labels: list[LabelOut]
    members: list[BoardMemberOut]


class ArchivedOut(Schema):
    columns: list[ColumnOut]
    cards: list[CardSummaryOut]


class CardListOut(Schema):
    total: int
    cards: list[CardSummaryOut]


class ChangeOut(Schema):
    uuid: UUID
    created: datetime
    author_name: str
    author_is_assistant: bool
    action: str
    object_type: str
    object_uuid: UUID | None
    object_name: str
    card_uuid: UUID | None
    board_uuid: UUID | None
    board_name: str
    summary: str
    changes: list[dict]


class ChangeListOut(Schema):
    changes: list[ChangeOut]
    has_more: bool = Field(description='Whether to query again immediately with the value of next_since.')
    next_since: datetime = Field(description='Send this value as since in the next query.')


class BoardIn(Schema):
    organization: UUID
    name: str
    description: str = ''
    color: Color = Field(None, description='The default is a color no board of the organization uses yet.')


class BoardPatch(Schema):
    name: str = None
    description: str = None
    color: Color = None


class ColumnIn(Schema):
    name: str


class ColumnMoveIn(Schema):
    position: int = Field(ge=0, description='Counted from 0.')


class LabelIn(Schema):
    name: str
    color: Color = 'teal'


class LabelPatch(Schema):
    name: str = None
    color: Color = None


class CardIn(Schema):
    title: str
    description: str = Field('', description='Markdown.')
    start_date: date | None = None
    due_date: date | None = None
    labels: list[UUID] = []
    assignees: list[UUID] = Field([], description='Members of the board.')
    position: int | None = Field(None, ge=0, description='Counted from 0. The default is the end of the column.')


class CardPatch(Schema):
    version: int = Field(description='The version you read. The update is rejected if the card has a newer one.')
    title: str = None
    description: str = Field(None, description='Markdown.')
    start_date: date | None = None
    due_date: date | None = None
    completed: bool = None
    labels: list[UUID] = Field(None, description='Replaces all labels.')
    assignees: list[UUID] = Field(None, description='Replaces all assignees.')


class CardMoveIn(Schema):
    column: UUID
    position: int | None = Field(None, ge=0, description='Counted from 0. The default is the end of the column.')


class ChecklistIn(Schema):
    title: str
    items: list[str] = []


class ChecklistPatch(Schema):
    title: str


class ChecklistItemIn(Schema):
    text: str
    completed: bool = False


class ChecklistItemPatch(Schema):
    text: str = None
    completed: bool = None


class CommentIn(Schema):
    text: str = Field(description='Markdown.')
