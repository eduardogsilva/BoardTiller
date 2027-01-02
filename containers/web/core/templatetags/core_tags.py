from django import template
from django.conf import settings
from django.urls import reverse
from django.utils.dateparse import parse_date
from django.utils.formats import date_format
from django.utils.text import capfirst
from django.utils.translation import gettext as _

from activity.sentences import OBJECT_TYPES, describe_html, translate_author, translate_background
from boards.table_display import display_tile
from boards.unsplash import get_website_url
from core.markdown import render_markdown
from core.updates import get_new_version

register = template.Library()

DATE_FIELDS = {'start_date', 'due_date', 'expires_at'}
# Options separated by commas.
LIST_FIELDS = {'permissions', 'webhook_events'}
TRANSLATED_FIELDS = {
    'completed', 'color', 'role', 'type', 'summary', 'show_row_summary', 'in_row_summary'}


@register.simple_tag
def installed_version():
    return settings.VERSION


@register.simple_tag
def new_version():
    return get_new_version()


@register.simple_tag
def toast_action(message):
    """The button of a message. Its extra tags have the address of an undo, or the label and the address of a link."""
    label, _separator, url = message.extra_tags.rpartition('|')
    return {'label': label, 'url': url} if url else None


@register.filter
def markdown(text):
    return render_markdown(text)


@register.simple_tag
def sentence(entry, opens_dialog=False):
    return describe_html(entry, opens_dialog)


@register.filter
def object_type(entry):
    return OBJECT_TYPES.get(entry.object_type, entry.object_type)


@register.simple_tag
def change_value(change, key):
    """A value stored in the activity log, in the language and date format of the reader."""
    value = change.get(key, '')
    if change['field'].startswith('cell:'):
        return format_cell(change, value)
    if change['field'] in LIST_FIELDS or change['field'].startswith('column:'):
        return ', '.join(_(option) for option in value.split(', ')) if value else ''
    if change['field'] in DATE_FIELDS and value:
        return date_format(parse_date(value), 'SHORT_DATE_FORMAT')
    if change['field'] == 'background':
        return translate_background(value)
    return _(value) if value and change['field'] in TRANSLATED_FIELDS else value


def format_cell(change, value):
    """The value of a table cell, whose type is stored with the change."""
    if change['type'] == 'date' and value:
        return date_format(parse_date(value), 'SHORT_DATE_FORMAT')
    return _(value) if value and change['type'] == 'checkbox' else value


@register.simple_tag
def table_tile(card):
    return display_tile(card.table) if hasattr(card, 'table') else None


@register.simple_tag
def unsplash_url():
    return get_website_url()


@register.filter
def translate_text(text):
    return _(text) if text else ''


@register.filter
def author_name(name):
    return translate_author(name)


@register.filter
def field_label(label):
    """The label stored with a change is the name of the field, capitalized."""
    return capfirst(_(label[:1].lower() + label[1:]))


@register.inclusion_tag('includes/avatar.html')
def avatar(user, size='sm', expands=False, opens=False, board=None):
    """The initials of a person. They can expand to the name with the mouse, and open the card of the person."""
    return {
        'person': user, 'size': size, 'expands': expands, 'person_url': get_person_url(user, board) if opens else ''}


@register.inclusion_tag('includes/person_name.html')
def person_name(user, board=None):
    """The name of a person, which opens the card of the person."""
    return {'person': user, 'person_url': get_person_url(user, board)}


def get_person_url(user, board_uuid):
    url = reverse('person_card', args=[user.uuid])
    return f'{url}?board={board_uuid}' if board_uuid else url
