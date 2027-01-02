from datetime import date, datetime
from typing import Literal
from uuid import UUID

from ninja import Field, Schema
from pydantic import ConfigDict

from boards.models import Board, BoardBackground, Card, Sprint, TableColumn
from core.colors import COLOR_CHOICES

Color = Literal[tuple(value for value, label in COLOR_CHOICES)]
ColumnType = Literal[tuple(value for value, label in TableColumn.TYPE_CHOICES)]
ColumnSummary = Literal[tuple(value for value, label in TableColumn.SUMMARY_CHOICES)]
Role = Literal['owner', 'admin', 'editor', 'read_only', 'integration']


class InputSchema(Schema):
    """Values sent by a client. An unknown field is an error, or a misspelled name would look like a saved change."""

    model_config = ConfigDict(extra='forbid')


class ErrorOut(Schema):
    code: str
    message: str
    fields: dict[str, list[str]] = Field({}, description='Messages by field, for invalid values.')


class MemberOut(Schema):
    uuid: UUID
    name: str
    kind: Literal['person', 'assistant', 'integration']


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
    card_limit: int | None = Field(description='Recommended maximum number of cards.')
    position: int
    archived: bool


CardType = Literal[tuple(Card.Type.values)]
Points = Literal[tuple(Card.POINTS)]


class EpicOut(Schema):
    uuid: UUID
    name: str
    color: Color


class SprintOut(Schema):
    uuid: UUID
    name: str
    goal: str
    start_date: date
    end_date: date
    status: Literal[tuple(Sprint.Status.values)]
    points_planned: int = Field(description='Saved when the sprint starts.')
    points_completed: int = Field(description='Saved when the sprint is completed.')
    cards_planned: int
    cards_completed: int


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
    entered_column_at: datetime
    type: CardType = Field(description='For boards in Scrum mode, as the three next fields.')
    points: Points | None
    epic_uuid: UUID | None
    sprint_uuid: UUID | None = Field(description='null means the backlog.')
    labels: list[LabelOut]
    assignees: list[MemberOut]
    decision_request: str = Field(description='A question that only a person can answer, up to 500 characters. Empty when there is none.')
    version: int = Field(description='Send this value when updating the card.')
    checklist_items_total: int
    checklist_items_completed: int
    comments_total: int
    attachments_total: int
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


class TableColumnOut(Schema):
    uuid: UUID
    name: str
    type: ColumnType
    options: list[str]
    decimal_places: int
    symbol: str
    summary: ColumnSummary | None
    in_row_summary: bool
    is_hidden: bool


class ColumnSummaryOut(Schema):
    type: ColumnSummary
    value: str | None = Field(None, description='For numbers and dates.')
    selected: int | None = Field(None, description='Selected checkboxes.')
    total: int | None = Field(None, description='Rows, for checkboxes.')
    options: dict[str, int] | None = Field(None, description='Number of rows with each option.')


class RowSummaryOut(Schema):
    sum: str | None = Field(None, description='Sum of the numbers.')
    selected: int | None = Field(None, description='Selected checkboxes.')
    total: int | None = Field(None, description='Checkboxes.')


class TableOut(Schema):
    uuid: UUID
    card_uuid: UUID
    title_column: str = Field(description='The name of the column that identifies each row.')
    show_row_summary: bool
    columns: list[TableColumnOut]
    rows_total: int
    summaries: dict[str, ColumnSummaryOut] = Field(description='By the name of the column.')
    grand_total: RowSummaryOut | None


class TableRowOut(Schema):
    uuid: UUID
    version: int = Field(description='Send this value when updating the row.')
    values: dict[str, str | bool | None] = Field(
        description='By the name of the column. Numbers are text, to keep their exact value.')
    summary: RowSummaryOut | None


class TableWithRowsOut(TableOut):
    rows: list[TableRowOut] = Field(description='Up to 200 rows. Use offset for the next ones.')


class TableRowsOut(Schema):
    rows: list[TableRowOut]
    table: TableOut


class AttachmentOut(Schema):
    uuid: UUID
    name: str
    size: int = Field(description='In bytes.')
    content_type: str
    author_name: str
    created: datetime
    download_url: str = Field(description='Requires the API key.')


class AttachmentTextOut(Schema):
    name: str
    text: str
    is_complete: bool = Field(description='False if only the beginning of the file was returned.')


class CardOut(CardSummaryOut):
    description: str
    checklists: list[ChecklistOut]
    table: TableOut | None = Field(description='Without the rows.')
    attachments: list[AttachmentOut]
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
    mode: Literal[tuple(Board.Mode.values)] = Field(description='Chosen by people in the interface. Read only.')
    background: BackgroundOut | None = Field(description='Chosen by people in the interface. Read only.')
    organization: OrganizationOut
    role: Role = Field(description='What you can do in this board.')
    url: str


class BoardColumnOut(ColumnOut):
    cards: list[CardSummaryOut]


class BoardOut(BoardSummaryOut):
    assistant_instructions: str = Field(
        description='Written by the people who manage the board. Follow them. Read only.')
    columns: list[BoardColumnOut] = Field(description='In Scrum mode, only with the cards of the active sprint.')
    labels: list[LabelOut]
    epics: list[EpicOut]
    sprints: list[SprintOut] = Field(description='The active and planned ones.')
    members: list[BoardMemberOut]


class BacklogOut(Schema):
    total: int
    cards: list[CardSummaryOut] = Field(description='In order of priority.')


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


class BoardIn(InputSchema):
    organization: UUID
    name: str
    description: str = ''
    color: Color = Field(None, description='The default is a color no board of the organization uses yet.')


class BoardDuplicateIn(InputSchema):
    name: str = Field(None, description='The default is the name of the original followed by "(copy)".')
    organization: UUID = Field(None, description='An organization of the same account. The default is the same one.')
    include_cards: bool = Field(False, description='Copies up to 500 cards, without comments, attachments and assignees.')


class BoardPatch(InputSchema):
    name: str = None
    description: str = None
    color: Color = None


CARD_LIMIT = 'Recommended maximum number of cards. Moving a card to a column above its limit is still possible.'


class ColumnIn(InputSchema):
    name: str
    card_limit: int | None = Field(None, description=CARD_LIMIT)


class ColumnPatch(InputSchema):
    name: str = None
    card_limit: int | None = Field(None, description=f'{CARD_LIMIT} null removes it.')


class ColumnMoveIn(InputSchema):
    position: int = Field(ge=0, description='Counted from 0.')


class LabelIn(InputSchema):
    name: str
    color: Color = 'teal'


class LabelPatch(InputSchema):
    name: str = None
    color: Color = None


class CardIn(InputSchema):
    title: str
    description: str = Field('', description='Markdown.')
    start_date: date | None = None
    due_date: date | None = None
    labels: list[UUID] = []
    assignees: list[UUID] = Field([], description='Members of the board.')
    decision_request: str = Field('', description='A question that only a person can answer.')
    type: CardType = 'task'
    points: Points | None = None
    epic: UUID | None = None
    sprint: UUID | None = Field(None, description='In Scrum mode, a card without a sprint is in the backlog.')
    position: int | None = Field(None, ge=0, description='Counted from 0. The default is the end of the column.')


class CardPatch(InputSchema):
    version: int = Field(description='The version you read. The update is rejected if the card has a newer one.')
    title: str = None
    description: str = Field(None, description='Markdown.')
    start_date: date | None = None
    due_date: date | None = None
    completed: bool = None
    decision_request: str = Field(None, description='A question for a person. An empty text withdraws it.')
    labels: list[UUID] = Field(None, description='Replaces all labels.')
    assignees: list[UUID] = Field(None, description='Replaces all assignees.')
    type: CardType = None
    points: Points | None = None
    epic: UUID | None = None
    sprint: UUID | None = Field(None, description='null moves the card to the backlog.')


class CardPlanIn(InputSchema):
    sprint: UUID | None = Field(description='null means the backlog.')
    position: int | None = Field(None, ge=0, description='Counted from 0. The default is the end.')


class EpicIn(InputSchema):
    name: str
    color: Color = 'teal'


class EpicPatch(InputSchema):
    name: str = None
    color: Color = None


class SprintIn(InputSchema):
    name: str
    goal: str = ''
    start_date: date
    end_date: date


class SprintPatch(InputSchema):
    name: str = None
    goal: str = None
    start_date: date = None
    end_date: date = None


class SprintCompleteIn(InputSchema):
    target: UUID | None = Field(None, description='Planned sprint that receives the unfinished cards. The default is the '
                                                  'backlog.')


class CardMoveIn(InputSchema):
    column: UUID
    position: int | None = Field(None, ge=0, description='Counted from 0. The default is the end of the column.')


class AttachmentIn(InputSchema):
    name: str = Field(description='File name with its extension, such as report.csv.')
    content_base64: str = Field(description='Content of the file encoded in Base64. Up to 1.5 MB before encoding.')


class ChecklistIn(InputSchema):
    title: str
    items: list[str] = []


class ChecklistPatch(InputSchema):
    title: str


class ChecklistItemIn(InputSchema):
    text: str
    completed: bool = False


class ChecklistItemPatch(InputSchema):
    text: str = None
    completed: bool = None


class TableColumnIn(InputSchema):
    name: str
    type: ColumnType = 'text'
    options: list[str] = Field([], description='Required for the option type.')
    decimal_places: int = Field(0, ge=0, le=6, description='For numbers.')
    symbol: str = Field('', description='For numbers. Currency or unit, such as $ or kg.')
    summary: ColumnSummary | Literal[''] = Field(
        '', description='Numbers: sum, average, lowest or highest. Dates: earliest or latest. '
                        'Options and checkboxes: count.')
    in_row_summary: bool = Field(True, description='For numbers and checkboxes.')
    is_hidden: bool = Field(False, description='Hides the column in the card. Its values are kept.')


class TableColumnPatch(InputSchema):
    name: str = None
    type: ColumnType = Field(None, description='Cannot change while the column has values.')
    options: list[str] = Field(None, description='Replaces all options. Those in use must be kept.')
    decimal_places: int = Field(None, ge=0, le=6)
    symbol: str = None
    summary: ColumnSummary | Literal[''] = None
    in_row_summary: bool = None
    is_hidden: bool = None
    position: int = Field(None, ge=0, description='Counted from 0.')


class TableIn(InputSchema):
    columns: list[TableColumnIn]
    title_column: str = Field('', description='Name of the column that identifies each row. The default is the first.')
    show_row_summary: bool = Field(False, description='Adds the sum of the numbers and the count of the checkboxes.')


class TablePatch(InputSchema):
    title_column: str = Field(None, description='Name of the column that identifies each row.')
    show_row_summary: bool = None


CellValue = bool | int | float | str | None


class TableRowsIn(InputSchema):
    rows: list[dict[str, CellValue]] = Field(description='One object for each row, with the values by column name.')


class TableRowPatch(InputSchema):
    version: int = Field(description='The version you read. The update is rejected if the row has a newer one.')
    values: dict[str, CellValue] = Field(
        description='Only the cells to change, by column name. Null clears a cell.')


class CommentIn(InputSchema):
    text: str = Field(description='Markdown.')
