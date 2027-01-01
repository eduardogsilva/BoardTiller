"""Prepares the table of a card for the interface, in the language and formats of the reader."""

import re
import unicodedata
from datetime import date
from decimal import Decimal

from django.utils.formats import date_format, get_format, number_format
from django.utils.translation import gettext as _

from boards.models import TableColumn
from boards.tables import get_columns, get_summarized_columns, summarize_cells, summarize_column

ROWS_SHOWN = 200
OPTIONS_KEPT = 50
MAX_OPTION_LENGTH = 100
FILTER_FROM_ROWS = 5


def format_number(value, decimal_places, symbol=''):
    """Currency symbols come before the number, and units after it."""
    text = number_format(Decimal(value), decimal_places, force_grouping=True)
    if not symbol:
        return text
    is_currency = any(unicodedata.category(character) == 'Sc' for character in symbol)
    return f'{symbol} {text}' if is_currency else f'{text} {symbol}'


def parse_local_number(text):
    """A number typed in the format of the reader, as text with a decimal point."""
    text = re.sub(r'\s', '', text)
    thousands = re.escape(get_format('THOUSAND_SEPARATOR'))
    separators = [character for character in text if character in '.,']
    if len(set(separators)) == 2:
        # The last one separates the decimal places.
        grouping = ',' if separators[-1] == '.' else '.'
        text = text.replace(grouping, '')
    elif re.fullmatch(rf'[+-]?\d{{1,3}}({thousands}\d{{3}})+', text):
        return re.sub(thousands, '', text)
    return text.replace(',', '.')


def format_value(column, value):
    if value is None:
        return ''
    if column.type == TableColumn.NUMBER:
        return format_number(value, column.decimal_places, column.symbol)
    if column.type == TableColumn.DATE:
        return date_format(date.fromisoformat(value), 'SHORT_DATE_FORMAT')
    if column.type == TableColumn.CHECKBOX:
        return _('Yes')
    return value


def format_count(summary):
    return _('%(selected)d of %(total)d') % {'selected': summary['selected'], 'total': summary['total']}


def format_column_summary(column, summary):
    if not summary:
        return ''
    if 'options' in summary:
        return ', '.join(f'{option}: {count}' for option, count in summary['options'].items() if count)
    if 'selected' in summary:
        return format_count(summary)
    return format_value(column, summary['value'])


def format_row_summary(columns, summary):
    parts = []
    numbers = [column for column in columns if column.type == TableColumn.NUMBER]
    if 'sum' in summary:
        symbols = {column.symbol for column in numbers}
        parts.append(format_number(
            summary['sum'], max(column.decimal_places for column in numbers),
            symbols.pop() if len(symbols) == 1 else ''))
    if 'selected' in summary:
        parts.append(format_count(summary))
    return ' | '.join(parts)


def get_sort_key(column):
    def get_key(row):
        value = row.values[column.key]
        if column.type == TableColumn.NUMBER:
            return Decimal(value)
        if column.type == TableColumn.OPTION:
            return column.options.index(value)
        if column.type in (TableColumn.TEXT, TableColumn.LINK):
            return unicodedata.normalize('NFKD', value).encode('ascii', 'ignore').decode().casefold(), value
        return value
    return get_key


def sort_rows(rows, columns, sort):
    """Sorts by the uuid of a column, with a minus sign for descending. Empty cells stay at the end."""
    column = next((column for column in columns if column.key == sort.removeprefix('-')), None)
    if column is None:
        return rows
    filled = [row for row in rows if column.key in row.values]
    empty = [row for row in rows if column.key not in row.values]
    return sorted(filled, key=get_sort_key(column), reverse=sort.startswith('-')) + empty


def get_option(request, card, name):
    return request.session.get(f'table_{name}', {}).get(str(card.uuid), '')


def save_option(request, card, name, value):
    """Options are kept while the session lasts, for the tables used last."""
    value = value[:MAX_OPTION_LENGTH]
    if value != get_option(request, card, name):
        saved = {
            key: option for key, option in request.session.get(f'table_{name}', {}).items() if key != str(card.uuid)}
        if value:
            saved[str(card.uuid)] = value
        request.session[f'table_{name}'] = dict(list(saved.items())[-OPTIONS_KEPT:])


def select_option(request, card, name):
    """The order or the filter chosen by the person for this table."""
    if name in request.GET:
        save_option(request, card, name, request.GET[name])
    return get_option(request, card, name)


def select_filter(request, card):
    """The filter of the rows, and the one that was removed because the card was opened from a search.

    The row found by the search could be hidden by the filter that the person used before.
    """
    if 'find' in request.GET:
        save_option(request, card, 'removed', '')
    elif request.GET.get('match') and get_option(request, card, 'find'):
        save_option(request, card, 'removed', get_option(request, card, 'find'))
        save_option(request, card, 'find', '')
    return select_option(request, card, 'find'), get_option(request, card, 'removed')


def simplify(text):
    """Without accents and capital letters, to compare."""
    return ''.join(
        character for character in unicodedata.normalize('NFKD', text) if not unicodedata.combining(character)).casefold()


def filter_rows(rows, columns, search):
    """The rows with all the words, in any of their cells, as they are displayed."""
    words = simplify(search).split()
    return [row for row in rows if all(
        word in simplify(' '.join(format_value(column, row.values.get(column.key)) for column in columns))
        for word in words)]


def display_table(table, sort='', show_all=False, search='', removed_search=''):
    every_column = get_columns(table)
    columns = [every_column[0], *(column for column in every_column[1:] if not column.is_hidden)]
    included = get_summarized_columns(table, every_column)
    rows = sort_rows(list(table.rows.all()), every_column, sort)
    total = len(rows)
    summaries = table.totals.get('columns', {})
    grand_total = table.totals.get('grand_total', {})
    if search.strip():
        # The summaries are those of the rows found.
        rows = filter_rows(rows, columns, search)
        summaries = {column.key: summarize_column(column, rows) for column in columns[1:]}
        grand_total = summarize_cells(included, rows)
    shown = rows if show_all else rows[:ROWS_SHOWN]
    return {
        'table': table, 'title_column': columns[0],
        'columns': [{
            'column': column, 'is_sorted': sort.removeprefix('-') == column.key,
            'next_sort': f'-{column.key}' if sort == column.key else column.key,
            'summary': format_column_summary(column, summaries.get(column.key)),
        } for column in columns],
        'rows': [{
            'row': row, 'title': format_value(columns[0], row.values.get(columns[0].key)),
            'cells': [{
                'column': column, 'value': row.values.get(column.key, ''),
                'text': format_value(column, row.values.get(column.key)),
            } for column in columns[1:]],
            'summary': format_row_summary(included, summarize_cells(included, [row])),
        } for row in shown],
        'has_row_summary': bool(included),
        'has_summaries': bool(included) or any(summaries.values()),
        'grand_total': format_row_summary(included, grand_total) if included else '',
        'sort': sort, 'is_descending': sort.startswith('-'),
        'sort_options': [
            (f'{prefix}{column.key}', label % {'name': column.name}) for column in columns
            for prefix, label in (('', _('%(name)s, ascending')), ('-', _('%(name)s, descending')))],
        'total': total, 'found': len(rows), 'hidden': len(rows) - len(shown), 'search': search.strip(),
        'removed_search': removed_search,
        'can_filter': total > FILTER_FROM_ROWS or bool(search.strip()),
        'hidden_columns': len(every_column) - len(columns),
    }


def display_tile(table):
    """The number of rows and the summaries, already calculated, for the card in the board."""
    summaries = table.totals.get('columns', {})
    return {
        'rows': table.totals.get('rows', 0),
        'summaries': [
            {'name': column.name, 'text': text} for column in table.columns.all()
            if not column.is_hidden and (text := format_column_summary(column, summaries.get(column.key)))],
    }
