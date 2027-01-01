"""Copies of boards, columns and cards, and the templates of new boards and tables."""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, pgettext

from boards import scrum, services, tables
from boards.models import BoardBackground, Checklist, ChecklistItem, Sprint, Table, TableColumn, TableRow
from core.permissions import CARDS_MANAGE
from tenancy.access import require_actor_permission

MAX_COPIED_CARDS = 500
BOARD_TEMPLATES = [
    ('', gettext_lazy('Empty board')),
    ('basic', gettext_lazy('To do, Doing, Done')),
    ('kanban', gettext_lazy('Kanban with limits')),
    ('expenses', gettext_lazy('Expenses')),
]
TABLE_TEMPLATES = [
    ('simple', gettext_lazy('Simple'), 'ti-table'),
    ('expenses', gettext_lazy('Expenses'), 'ti-receipt'),
    ('shopping', gettext_lazy('Shopping list'), 'ti-shopping-cart'),
]
BACKGROUND_FIELDS = ['style', 'color', 'seed', 'photo_code', 'photo_url', 'photographer_name', 'photographer_url']
TABLE_COLUMN_FIELDS = [
    'name', 'type', 'options', 'decimal_places', 'symbol', 'summary', 'in_row_summary', 'is_hidden',
    'position']


def get_table_columns(template):
    """The columns of a template, in the language of the person."""
    money = {'type': TableColumn.NUMBER, 'decimal_places': 2, 'summary': TableColumn.SUM}
    if template == 'expenses':
        return [
            {'name': _('Item')}, {'name': _('Date'), 'type': TableColumn.DATE},
            {'name': _('Category'), 'type': TableColumn.OPTION,
             'options': [_('Transport'), _('Lodging'), _('Food'), _('Other')]},
            {'name': _('Amount'), **money},
        ]
    if template == 'shopping':
        return [
            {'name': _('Item')}, {'name': _('Quantity'), 'type': TableColumn.NUMBER},
            {'name': _('Price'), **money}, {'name': _('Bought'), 'type': TableColumn.CHECKBOX, 'summary': TableColumn.COUNT},
        ]
    return [{'name': _('Item')}]


def get_board_columns(template):
    """The names and the card limits of the columns of a template."""
    return {
        'basic': [
            (pgettext('column', 'To do'), None), (pgettext('column', 'Doing'), None),
            (pgettext('column', 'Done'), None),
        ],
        'kanban': [
            (pgettext('column', 'Backlog'), None), (pgettext('column', 'Ready'), 5),
            (pgettext('column', 'In progress'), 3), (pgettext('column', 'Review'), 3), (pgettext('column', 'Done'), None),
        ],
        'expenses': [
            (pgettext('column', 'Planned'), None), (pgettext('column', 'To pay'), None),
            (pgettext('column', 'Paid'), None),
        ],
    }.get(template, [])


@transaction.atomic
def create_from_template(actor, organization, template='', **values):
    board = services.create_board(actor, organization, **values)
    columns = [services.create_column(actor, board, *column) for column in get_board_columns(template)]
    if template == 'expenses':
        card = services.create_card(actor, columns[0], _('Expenses'))
        tables.create_table(actor, card, get_table_columns('expenses'))
    return board


def get_copy_name(name, max_length):
    suffix = f' ({_("copy")})'
    return name[:max_length - len(suffix)] + suffix


def check_total(total):
    if total > MAX_COPIED_CARDS:
        raise ValidationError(_('Up to %(count)d cards can be copied at a time.') % {'count': MAX_COPIED_CARDS})


def copy_contents(source, card):
    """The checklists and the table. The entry of the new card in the activity log covers them."""
    for checklist in source.checklists.prefetch_related('items'):
        new = Checklist.objects.create(
            tenant=card.tenant, card=card, title=checklist.title, position=checklist.position)
        ChecklistItem.objects.bulk_create([
            ChecklistItem(tenant=card.tenant, checklist=new, text=item.text, position=item.position)
            for item in checklist.items.all()])
    table = Table.objects.filter(card=source).first()
    if table is None:
        return
    new = Table.objects.create(tenant=card.tenant, card=card, show_row_summary=table.show_row_summary)
    keys = {}
    for column in table.columns.all():
        copied = TableColumn.objects.create(
            tenant=card.tenant, table=new, **{name: getattr(column, name) for name in TABLE_COLUMN_FIELDS})
        keys[column.key] = copied.key
        if column == table.title_column:
            new.title_column = copied
    TableRow.objects.bulk_create([
        TableRow(tenant=card.tenant, table=new, position=row.position,
                 values={keys[key]: value for key, value in row.values.items() if key in keys})
        for row in table.rows.all()])
    new.save()
    tables.update_totals(new)
    new.refresh_from_db()


def copy_card(actor, source, column, title=None, position=None, labels=None, epics=None):
    """Labels and epics have the objects of another board that replace the original ones."""
    is_same_board = source.column.board == column.board
    values = {name: getattr(source, name) for name in ('description', 'start_date', 'due_date', 'type', 'points')}
    if is_same_board:
        sprint = source.sprint if source.sprint and source.sprint.status != Sprint.Status.COMPLETED else None
        values.update({
            'epic': source.epic, 'sprint': sprint, 'labels': list(source.labels.all()),
            'assignees': list(source.assignees.all())})
    else:
        values.update({
            'epic': epics.get(source.epic), 'labels': [labels[label] for label in source.labels.all()]})
    card = services.create_card(actor, column, title or source.title, position, source=source, **values)
    copy_contents(source, card)
    return card


@transaction.atomic
def duplicate_card(actor, card):
    services.begin(actor, CARDS_MANAGE, card)
    services.require_active(card)
    siblings = [sibling.pk for sibling in services.active_cards(card.column)]
    return copy_card(
        actor, card, card.column, get_copy_name(card.title, 250), position=siblings.index(card.pk) + 1)


@transaction.atomic
def duplicate_column(actor, column):
    require_actor_permission(actor, CARDS_MANAGE, column)
    services.require_active(column)
    cards = list(services.active_cards(column))
    check_total(len(cards))
    new = services.create_column(
        actor, column.board, get_copy_name(column.name, 100), column.card_limit, source=column)
    for card in cards:
        copy_card(actor, card, new)
    siblings = [sibling.pk for sibling in services.active_columns(column.board)]
    return services.move_column(actor, new, position=siblings.index(column.pk) + 1)


@transaction.atomic
def duplicate_board(actor, board, organization=None, include_cards=False, **values):
    """The source only needs to be visible to the person, which the caller has already checked."""
    organization = organization or board.organization
    if organization.tenant != board.tenant:
        raise ValidationError({'organization': _('Select an organization of the same account.')})
    values = {'name': get_copy_name(board.name, 100), 'description': board.description, **values}
    new = services.create_board(
        actor, organization, source=board, glass=board.glass, mode=board.mode,
        shows_column_age=board.shows_column_age, assistant_instructions=board.assistant_instructions, **values)
    background = BoardBackground.objects.filter(board=board).first()
    if background:
        BoardBackground.objects.create(
            tenant=new.tenant, board=new, **{name: getattr(background, name) for name in BACKGROUND_FIELDS})
    labels = {label: services.save_label(actor, new, None, label.name, label.color) for label in board.labels.all()}
    columns = list(services.active_columns(board))
    epics = {}
    if include_cards:
        check_total(sum(services.active_cards(column).count() for column in columns))
        epics = {epic: scrum.save_epic(actor, new, None, epic.name, epic.color) for epic in board.epics.all()}
    for column in columns:
        copied = services.create_column(actor, new, column.name, column.card_limit)
        if include_cards:
            for card in services.active_cards(column):
                copy_card(actor, card, copied, labels=labels, epics=epics)
    return new
