"""Words of a search compared with the cells of tables, in the format of the reader or as they are stored."""
import re
import unicodedata

from django import forms
from django.core.exceptions import ValidationError
from django.utils.formats import get_format


def simplify(text):
    """Without accents and capital letters, to compare."""
    characters = unicodedata.normalize('NFKD', text)
    return ''.join(character for character in characters if not unicodedata.combining(character)).casefold()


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


def get_stored_pattern(word):
    """A regular expression for the stored text, in quotes, of a number or date typed in the format of the reader.

    It is empty for other words, and for whole numbers without separators, which are found as they are.
    """
    try:
        return f'"{forms.DateField().to_python(word).isoformat()}"'
    except ValidationError:
        pass
    # A currency symbol may be next to the number.
    start = max((
        index + 1 for index, character in enumerate(word) if unicodedata.category(character) == 'Sc'), default=0)
    number = parse_local_number(word[start:])
    parts = re.fullmatch(r'([+-]?)([0-9]+)(?:\.([0-9]+))?', number)
    if not parts or (number == word and not parts[3]):
        return ''
    sign, whole, decimals = parts.groups()
    sign = '-' if sign == '-' else '-?'
    whole = whole.lstrip('0') or '0'
    if decimals is None:
        return rf'"{sign}{whole}(\.[0-9]*)?"'
    digits = decimals.rstrip('0')
    if not digits:
        return rf'"{sign}{whole}(\.0*)?"'
    return rf'"{sign}{whole}\.{digits}{"0*" if digits != decimals else "[0-9]*"}"'


def is_in_cell(word, value, text):
    """Whether a simplified word is in a cell, which has the stored value and the displayed text."""
    if value is None:
        return False
    if word in simplify(text):
        return True
    pattern = get_stored_pattern(word)
    return bool(pattern and re.search(pattern, f'"{value}"'))
