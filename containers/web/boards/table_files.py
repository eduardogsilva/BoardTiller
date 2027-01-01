"""Rows received from a spreadsheet, and the table as a file, in the formats of the person."""
import csv
import io
import re
import unicodedata
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.forms import DateField
from django.utils.formats import date_format, get_format, number_format
from django.utils.translation import gettext as _

from boards import tables
from boards.cell_matching import parse_local_number
from boards.models import TableColumn
from boards.table_display import get_visible_columns

MAX_FILE_SIZE = 2 * 1024 * 1024
MAX_ERRORS = 10
CURRENCY_PATTERN = re.compile(r'^([A-Z]{0,2}\$|[\u20ac\u00a3\u00a5])\s*(?=[\d+-])')
NO_VALUES = ('no', 'n', 'false', '0', 'nao')
YES_VALUES = ('yes', 'y', 'true', '1', 'x', 'sim', 's')
# A spreadsheet would run a text that starts with one of these as a formula.
FORMULA_STARTS = ('=', '+', '-', '@', '\t', '\r')


def get_delimiter():
    """Spreadsheets expect a semicolon where the comma separates the decimal places."""
    return ';' if get_format('DECIMAL_SEPARATOR') == ',' else ','


def write_cell(column, value):
    if value is None:
        return ''
    if column.type == TableColumn.NUMBER:
        return number_format(Decimal(value), column.decimal_places, use_l10n=True, force_grouping=False)
    if column.type == TableColumn.DATE:
        return date_format(date.fromisoformat(value), 'SHORT_DATE_FORMAT')
    if column.type == TableColumn.CHECKBOX:
        return _('Yes')
    return protect(value)


def protect(text):
    return f"'{text}" if text.startswith(FORMULA_STARTS) else text


def export_rows(table):
    columns = tables.get_columns(table)
    output = io.StringIO()
    writer = csv.writer(output, delimiter=get_delimiter())
    writer.writerow([protect(column.name) for column in columns])
    for row in table.rows.all():
        writer.writerow([write_cell(column, row.values.get(column.key)) for column in columns])
    # The mark at the start makes spreadsheets read the accents correctly.
    return '\ufeff' + output.getvalue()


def read_file(file):
    if file.size > MAX_FILE_SIZE:
        raise ValidationError(_('Select a file of up to 2 MB.'))
    content = file.read()
    try:
        return content.decode('utf-8-sig')
    except UnicodeDecodeError:
        return content.decode('cp1252', errors='replace')


def read_lines(text):
    """The lines and cells of a text copied from a spreadsheet or of a CSV file."""
    text = text.replace('\0', '').strip('\r\n')
    first = text.split('\n', 1)[0]
    delimiter = '\t' if '\t' in first else max((';', ','), key=first.count)
    try:
        lines = [[cell.strip() for cell in line] for line in csv.reader(io.StringIO(text), delimiter=delimiter)]
    except csv.Error:
        raise ValidationError(_('This content cannot be read as rows and columns.'))
    lines = [[cell[1:] if cell[:1] == "'" and cell[1:].startswith(FORMULA_STARTS) else cell for cell in line]
             for line in lines if any(line)]
    if not lines:
        raise ValidationError(_('Paste the rows or select a file.'))
    return lines


def parse_number(text, symbol=''):
    text = CURRENCY_PATTERN.sub('', text.strip())
    if symbol:
        text = text.removeprefix(symbol).removesuffix(symbol).strip()
    return parse_local_number(text)


def parse_date(text):
    return DateField().to_python(text).isoformat()


def parse_cell(column, text):
    if not text or column.type in (TableColumn.TEXT, TableColumn.LINK, TableColumn.OPTION):
        return text
    if column.type == TableColumn.NUMBER:
        return parse_number(text, column.symbol)
    if column.type == TableColumn.DATE:
        return parse_date(text)
    plain = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode().casefold()
    if plain in YES_VALUES or text == _('Yes'):
        return True
    if plain in NO_VALUES:
        return False
    raise ValidationError(_('Enter yes or no.'))


def suggest_column(name, texts):
    """A column whose type fits all its values."""
    texts = [text for text in texts if text]
    if not texts:
        return {'name': name}
    numbers = [parse_number(text) for text in texts]
    if all(tables.NUMBER_PATTERN.fullmatch(number) for number in numbers):
        symbols = {match.group(1) if (match := CURRENCY_PATTERN.match(text)) else '' for text in texts}
        places = min(max(len(number.partition('.')[2]) for number in numbers), 6)
        return {'name': name, 'type': TableColumn.NUMBER, 'decimal_places': places,
                'symbol': symbols.pop() if len(symbols) == 1 else ''}
    try:
        for text in texts:
            parse_date(text)
    except ValidationError:
        return {'name': name}
    return {'name': name, 'type': TableColumn.DATE}


@transaction.atomic
def import_rows(actor, table, text, has_header=True, creates_columns=False):
    """Adds all rows or, if any of them is invalid, none. Returns how many were added."""
    tables.begin_table(actor, table, table)
    lines = read_lines(text)
    columns = tables.get_columns(table)
    # Without names, only the columns that the person sees in the card receive the cells.
    visible = get_visible_columns(table)
    header = lines.pop(0) if has_header else [column.name for column in visible]
    if not lines:
        raise ValidationError(_('There are no rows below the column names.'))
    if max(map(len, lines)) > len(header):
        if not has_header and len(visible) < len(columns):
            raise ValidationError(_(
                'Some rows have more cells than there are visible columns. To fill in hidden columns, include the column '
                'names in the first row.'))
        raise ValidationError(_('Some rows have more cells than there are columns.'))
    if len({name.casefold() for name in header}) != len(header) or not all(header):
        raise ValidationError(_('Each column needs its own name in the first row.'))
    by_name = {column.name.casefold(): column for column in columns}
    missing = [name for name in header if name.casefold() not in by_name]
    if missing and not creates_columns:
        raise ValidationError(_('These columns do not exist: %(names)s.') % {'names': ', '.join(missing)})
    for name in missing:
        index = header.index(name)
        column = tables.add_column(actor, table, suggest_column(
            name, [line[index] for line in lines if index < len(line)]))
        by_name[name.casefold()] = column
    rows, errors = [], []
    for number, line in enumerate(lines, start=2 if has_header else 1):
        values = {}
        for name, cell in zip(header, line):
            column = by_name[name.casefold()]
            try:
                values[column.name] = parse_cell(column, cell)
                tables.parse_values([column], {column.name: values[column.name]})
            except ValidationError as error:
                errors.append(_('Row %(number)d, %(column)s: %(error)s') % {
                    'number': number, 'column': column.name, 'error': ' '.join(error.messages)})
        rows.append(values)
    if errors:
        hidden = len(errors) - MAX_ERRORS
        if hidden > 0:
            errors[MAX_ERRORS:] = [_('And %(count)d more errors.') % {'count': hidden}]
        raise ValidationError(errors)
    for start in range(0, len(rows), tables.MAX_ROWS_PER_REQUEST):
        tables.create_rows(actor, table, rows[start:start + tables.MAX_ROWS_PER_REQUEST])
    return len(rows)
