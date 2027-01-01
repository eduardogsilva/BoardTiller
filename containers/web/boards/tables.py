"""Tables of cards: the values of each type, the summaries and the actions that change them."""

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.db import transaction
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, gettext_noop

from activity.models import ActivityEntry
from activity.services import describe_fields, record
from boards.models import Table, TableColumn, TableRow
from boards.services import begin, next_position, place, require_active, save_new, save_values
from core.exceptions import ConflictError
from core.permissions import CARDS_MANAGE

MAX_ROWS = 1000
MAX_COLUMNS = 30
MAX_OPTIONS = 50
MAX_ROWS_PER_REQUEST = 100
MAX_TEXT_LENGTH = 1000
MAX_LINK_LENGTH = 2000
MAX_INTEGER_DIGITS = 15
NUMBER_PATTERN = re.compile(r'[+-]?(\d+(\.\d*)?|\.\d+)', re.ASCII)
COLUMN_FIELDS = ['name', 'type', 'options', 'symbol', 'summary']
# The activity log stores these labels capitalized, and displays them in the language of the reader.
DELETED_CONTENT_LABELS = [gettext_noop('columns'), gettext_noop('rows'), gettext_noop('values')]
SUMMARIZED_BY_ROW = (TableColumn.NUMBER, TableColumn.CHECKBOX)
validate_link = URLValidator(schemes=['http', 'https'], message=gettext_lazy('Enter a valid http or https address.'))


# Values

def parse_number(column, value):
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal, str)):
        raise ValidationError(_('Enter a number.'))
    text = str(value).strip()
    if isinstance(value, str) and not NUMBER_PATTERN.fullmatch(text):
        raise ValidationError(_('Enter a number.'))
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise ValidationError(_('Enter a number.'))
    if not number.is_finite():
        raise ValidationError(_('Enter a number.'))
    if abs(number) >= Decimal(10) ** MAX_INTEGER_DIGITS:
        raise ValidationError(_('Enter a number with up to %(count)d digits.') % {'count': MAX_INTEGER_DIGITS})
    rounded = round_number(number, column.decimal_places)
    if rounded != number:
        raise ValidationError(_('Enter a number with up to %(count)d decimal places.') % {
            'count': column.decimal_places})
    return f'{abs(rounded) if not rounded else rounded:f}'


def parse_date_value(column, value):
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except (AttributeError, ValueError):
        raise ValidationError(_('Enter a date in the format YYYY-MM-DD.'))


def parse_option(column, value):
    found = next((option for option in column.options if option.casefold() == str(value).strip().casefold()), None)
    if found is None:
        raise ValidationError(_('Select one of the options: %(options)s.') % {'options': ', '.join(column.options)})
    return found


def parse_checkbox(column, value):
    if not isinstance(value, bool):
        raise ValidationError(_('Enter true or false.'))
    return value


def parse_text(column, value):
    if not isinstance(value, str):
        raise ValidationError(_('Enter a text.'))
    if '\0' in value:
        raise ValidationError(_('Null characters are not allowed.'))
    limit = MAX_LINK_LENGTH if column.type == TableColumn.LINK else MAX_TEXT_LENGTH
    if len(value) > limit:
        raise ValidationError(_('Enter up to %(count)d characters.') % {'count': limit})
    return value.strip()


def parse_link(column, value):
    link = parse_text(column, value)
    validate_link(link)
    return link


PARSERS = {
    TableColumn.TEXT: parse_text, TableColumn.NUMBER: parse_number, TableColumn.DATE: parse_date_value,
    TableColumn.OPTION: parse_option, TableColumn.CHECKBOX: parse_checkbox, TableColumn.LINK: parse_link,
}


def parse_values(columns, values):
    """Checks the values of a row, received by column name. An empty value clears the cell."""
    by_name = {column.name.casefold(): column for column in columns}
    parsed = {}
    errors = {}
    for name, value in values.items():
        column = by_name.get(str(name).strip().casefold())
        if column is None:
            errors[name] = _('This column does not exist. Columns: %(columns)s.') % {
                'columns': ', '.join(column.name for column in columns)}
            continue
        if value is None or (isinstance(value, str) and not value.strip()):
            parsed[column.key] = None
            continue
        try:
            # An unselected checkbox is the same as an empty one.
            parsed[column.key] = PARSERS[column.type](column, value) or None
        except ValidationError as error:
            errors[column.name] = error.messages
    if errors:
        raise ValidationError(errors)
    return parsed


# Summaries

def round_number(number, decimal_places):
    return number.quantize(Decimal(1).scaleb(-decimal_places), rounding=ROUND_HALF_UP)


def summarize_column(column, rows):
    """The summary of a column, without formatting, or None. 'total' is the number of rows."""
    values = [row.values[column.key] for row in rows if column.key in row.values]
    if column.summary == TableColumn.COUNT:
        if column.type == TableColumn.CHECKBOX:
            return {'type': column.summary, 'selected': len(values), 'total': len(rows)}
        return {'type': column.summary, 'options': {option: values.count(option) for option in column.options}}
    if not column.summary or not values:
        return None
    if column.type == TableColumn.DATE:
        return {'type': column.summary, 'value': min(values) if column.summary == TableColumn.EARLIEST else max(values)}
    numbers = [Decimal(value) for value in values]
    value = {
        TableColumn.SUM: sum, TableColumn.LOWEST: min, TableColumn.HIGHEST: max,
        TableColumn.AVERAGE: lambda items: sum(items) / len(items),
    }[column.summary](numbers)
    return {'type': column.summary, 'value': f'{round_number(value, column.decimal_places):f}'}


def summarize_cells(columns, rows):
    """The sum of the numbers and the count of the checkboxes included in the row summary."""
    numbers = [column for column in columns if column.type == TableColumn.NUMBER]
    checkboxes = [column for column in columns if column.type == TableColumn.CHECKBOX]
    found = [Decimal(row.values[column.key]) for row in rows for column in numbers if column.key in row.values]
    summary = {}
    if found:
        decimal_places = max(column.decimal_places for column in numbers)
        summary['sum'] = f'{round_number(sum(found), decimal_places):f}'
    if checkboxes:
        summary['selected'] = sum(1 for row in rows for column in checkboxes if column.key in row.values)
        summary['total'] = len(checkboxes) * len(rows)
    return summary


def get_columns(table):
    """All columns, starting with the one that has the titles of the rows."""
    return sorted(table.columns.all(), key=lambda column: column.pk != table.title_column_id)


def get_summarized_columns(table, columns):
    """The columns that are part of the row summary. The titles never are."""
    if not table.show_row_summary:
        return []
    return [column for column in columns if column.in_row_summary and column.type in SUMMARIZED_BY_ROW
            and column.pk != table.title_column_id]


def update_totals(table):
    """Calculates the summaries again. Call it after any change, in the same transaction."""
    table = Table.objects.select_related('title_column').get(uuid=table.uuid)
    columns = get_columns(table)
    rows = list(table.rows.all())
    included = get_summarized_columns(table, columns)
    table.totals = {
        'rows': len(rows),
        'columns': {
            column.key: summary for column in columns if column.pk != table.title_column_id
            and (summary := summarize_column(column, rows))},
        'grand_total': summarize_cells(included, rows) if included else {},
    }
    table.save(update_fields=['totals', 'updated'])


def describe_row(row, columns):
    return ', '.join(f'{column.name}: {describe_cell(row.values[column.key])}' for column in columns
                     if column.key in row.values)


def describe_cell(value):
    """A cell in the activity log."""
    return 'Yes' if value is True else value


def describe_cells(columns, before, after):
    """The cells that differ. Unlike other fields, the names of the columns belong to the users."""
    changes = []
    for column in columns:
        previous, current = before.get(column.key), after.get(column.key)
        if previous == current:
            continue
        change = {'field': f'cell:{column.key}', 'label': column.name, 'type': column.type}
        if previous is not None:
            change['before'] = describe_cell(previous)
        if current is not None:
            change['after'] = describe_cell(current)
        changes.append(change)
    return changes


# Actions

def begin_table(actor, target, table):
    begin(actor, CARDS_MANAGE, target)
    table.refresh_from_db()
    require_active(table.card)


def require_version(target, version):
    if version is not None and version != target.version:
        latest = ActivityEntry.objects.filter(object_uuid=target.uuid).first()
        raise ConflictError(_('%(name)s changed this row while you were editing it.') % {
            'name': latest.user_name if latest else _('Someone')}, target)


def clean_column_values(column, values):
    """Removes what does not apply to the type, and checks the options and the summary."""
    column_type = values.get('type', column.type)
    values = dict(values)
    if 'options' in values or column_type != TableColumn.OPTION:
        options = list(dict.fromkeys(
            str(option).strip() for option in values.get('options', []) if str(option).strip()))
        values['options'] = options if column_type == TableColumn.OPTION else []
    options = values.get('options', column.options)
    if column_type == TableColumn.OPTION:
        if not options:
            raise ValidationError({'options': _('Enter at least one option.')})
        if len(options) > MAX_OPTIONS or max(map(len, options)) > 100:
            raise ValidationError({'options': _('Enter up to %(count)d options, with up to 100 characters each.') % {
                'count': MAX_OPTIONS}})
        if len({option.casefold() for option in options}) != len(options):
            raise ValidationError({'options': _('The options must be different from each other.')})
    if column_type != TableColumn.NUMBER:
        values.update({'decimal_places': 0, 'symbol': ''})
    allowed = TableColumn.SUMMARIES.get(column_type, [])
    if values.get('summary') and values['summary'] not in allowed:
        raise ValidationError({'summary': _('This summary does not apply to the type of the column.')})
    if values.get('summary', column.summary) not in allowed:
        values['summary'] = ''
    return values


def check_existing_values(column, values):
    """The values already saved must remain valid."""
    used = [row.values[column.key] for row in column.table.rows.all() if column.key in row.values]
    if not used:
        return
    if values.get('type', column.type) != column.type:
        raise ValidationError({'type': _('The type cannot change while the column has values.')})
    if column.type == TableColumn.OPTION:
        missing = sorted(set(used) - set(values.get('options', column.options)))
        if missing:
            raise ValidationError({'options': _('These options are in use: %(options)s.') % {
                'options': ', '.join(missing)}})
    places = values.get('decimal_places', column.decimal_places)
    if column.type == TableColumn.NUMBER and places < column.decimal_places:
        if any(round_number(Decimal(value), places) != Decimal(value) for value in used):
            raise ValidationError({'decimal_places': _('Some values have more decimal places.')})


def add_column(actor, table, values):
    if table.columns.count() >= MAX_COLUMNS:
        raise ValidationError(_('A table can have up to %(count)d columns.') % {'count': MAX_COLUMNS})
    column = TableColumn(tenant=table.tenant, table=table, position=next_position(table.columns))
    for name, value in clean_column_values(column, values).items():
        setattr(column, name, value)
    return save_new(actor, column, CARDS_MANAGE, COLUMN_FIELDS)


@transaction.atomic
def create_table(actor, card, columns, title_column='', show_row_summary=False):
    """Creates the table with its columns. The titles of the rows are in the first one, unless another is named."""
    begin(actor, CARDS_MANAGE, card)
    require_active(card)
    if Table.objects.filter(card=card).exists():
        raise ValidationError(_('This card already has a table.'))
    if not columns:
        raise ValidationError({'columns': _('Enter at least one column.')})
    table = save_new(
        actor, Table(tenant=card.tenant, card=card, show_row_summary=show_row_summary), CARDS_MANAGE, [])
    created = [add_column(actor, table, values) for values in columns]
    table.title_column = find_column(created, title_column) if title_column else created[0]
    table.save()
    update_totals(table)
    return table


def find_column(columns, name):
    found = next((column for column in columns if column.name.casefold() == name.strip().casefold()), None)
    if found is None:
        raise ValidationError({'title_column': _('This column does not exist.')})
    return found


@transaction.atomic
def update_table(actor, table, values):
    begin_table(actor, table, table)
    column = values.get('title_column')
    if column is not None and column.table != table:
        raise ValidationError({'title_column': _('This column does not exist.')})
    save_values(actor, table, CARDS_MANAGE, values)
    update_totals(table)
    return table


@transaction.atomic
def delete_table(actor, table):
    begin_table(actor, table, table)
    columns = get_columns(table)
    changes = [{'field': 'columns', 'label': 'Columns', 'before': ', '.join(column.name for column in columns)}]
    rows = '; '.join(describe_row(row, columns) for row in table.rows.all())
    if rows:
        changes.append({'field': 'rows', 'label': 'Rows', 'before': rows})
    record(actor, 'deleted', table, CARDS_MANAGE, changes)
    table.delete()


@transaction.atomic
def create_column(actor, table, values):
    begin_table(actor, table, table)
    column = add_column(actor, table, values)
    update_totals(table)
    return column


@transaction.atomic
def duplicate_column(actor, column, name):
    """Copies the column and its values, just after the original."""
    table = column.table
    begin_table(actor, column, table)
    copied = add_column(actor, table, {
        field: getattr(column, field) for field in (
            'type', 'options', 'decimal_places', 'symbol', 'summary', 'in_row_summary')} | {'name': name})
    for row in table.rows.all():
        if column.key in row.values:
            row.values[copied.key] = row.values[column.key]
            row.version += 1
            row.save()
    siblings = list(table.columns.all())
    place(copied, siblings, [sibling.pk for sibling in siblings].index(column.pk) + 1)
    update_totals(table)
    return copied


@transaction.atomic
def update_column(actor, column, values):
    begin_table(actor, column, column.table)
    values = clean_column_values(column, values)
    check_existing_values(column, values)
    save_values(actor, column, CARDS_MANAGE, values)
    update_totals(column.table)
    return column


@transaction.atomic
def move_column(actor, column, position):
    begin_table(actor, column, column.table)
    siblings = list(column.table.columns.all())
    previous = [sibling.pk for sibling in siblings]
    place(column, siblings, position)
    if previous != list(column.table.columns.values_list('pk', flat=True)):
        record(actor, 'reordered', column, CARDS_MANAGE)
    return column


@transaction.atomic
def delete_column(actor, column):
    """Also deletes its values. If it had the titles of the rows, the next column takes its place."""
    table = column.table
    begin_table(actor, column, table)
    others = [other for other in get_columns(table) if other.pk != column.pk]
    if not others:
        raise ValidationError(_('A table must have at least one column.'))
    changes = describe_fields(column, COLUMN_FIELDS, 'before')
    removed = []
    for row in table.rows.all():
        if column.key in row.values:
            title = str(row)
            removed.append(f'{title}: {describe_cell(row.values.pop(column.key))}')
            row.version += 1
            row.save()
    if removed:
        changes.append({'field': 'values', 'label': 'Values', 'before': '; '.join(removed)})
    record(actor, 'deleted', column, CARDS_MANAGE, changes)
    if table.title_column_id == column.pk:
        table.title_column = others[0]
        table.save()
    column.delete()
    update_totals(table)


@transaction.atomic
def create_rows(actor, table, rows):
    """Adds all rows or, if any of them is invalid, none."""
    begin_table(actor, table, table)
    if not 1 <= len(rows) <= MAX_ROWS_PER_REQUEST:
        raise ValidationError(_('Send from 1 to %(count)d rows.') % {'count': MAX_ROWS_PER_REQUEST})
    if table.rows.count() + len(rows) > MAX_ROWS:
        raise ValidationError(_('A table can have up to %(count)d rows.') % {'count': MAX_ROWS})
    columns = get_columns(table)
    position = next_position(table.rows)
    created = []
    errors = {}
    for index, values in enumerate(rows):
        try:
            parsed = parse_values(columns, values)
        except ValidationError as error:
            for name, messages in error.message_dict.items():
                errors[f'rows[{index}].{name}' if len(rows) > 1 else name] = messages
            continue
        cells = {key: value for key, value in parsed.items() if value is not None}
        if not cells:
            errors[f'rows[{index}]' if len(rows) > 1 else columns[0].name] = _('Enter at least one value.')
            continue
        created.append(TableRow(tenant=table.tenant, table=table, values=cells, position=position + index))
    if errors:
        raise ValidationError(errors)
    for row in created:
        row.save()
        record(actor, 'created', row, CARDS_MANAGE, describe_cells(columns, {}, row.values))
    update_totals(table)
    return created


@transaction.atomic
def update_row(actor, row, values, version=None):
    """Changes the received cells and keeps the others."""
    begin_table(actor, row, row.table)
    require_version(row, version)
    columns = get_columns(row.table)
    before = row.values
    cells = {**before, **parse_values(columns, values)}
    cells = {key: value for key, value in cells.items() if value is not None}
    if not cells:
        raise ValidationError(_('Enter at least one value.'))
    changes = describe_cells(columns, before, cells)
    if changes:
        row.values = cells
        row.version += 1
        row.save()
        record(actor, 'updated', row, CARDS_MANAGE, changes)
        update_totals(row.table)
    return row


@transaction.atomic
def delete_row(actor, row):
    begin_table(actor, row, row.table)
    record(actor, 'deleted', row, CARDS_MANAGE, describe_cells(get_columns(row.table), row.values, {}))
    row.delete()
    update_totals(row.table)
