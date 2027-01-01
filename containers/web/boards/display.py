"""The views of a board. All of them display the same cards, already filtered."""

import calendar
from collections import defaultdict
from datetime import timedelta

from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.formats import date_format, get_format
from django.utils.translation import gettext_lazy as _

from boards.models import BoardPreference, Label

View = BoardPreference.View
Group = BoardPreference.Group
VIEW_ICONS = [
    (View.BOARD, View.BOARD.label, 'ti-layout-kanban'), (View.LIST, View.LIST.label, 'ti-list'),
    (View.CALENDAR, View.CALENDAR.label, 'ti-calendar'), (View.TIMELINE, View.TIMELINE.label, 'ti-timeline'),
]
FILTER_NAMES = ['q', 'label', 'assignee', 'due', 'epic']
TIMELINE_WEEKS = 8
# In pixels, the same as in the style sheet.
TIMELINE_MIN_WIDTH = 960
SORTS = {
    'title': (_('Title'), lambda card: card.title.lower()),
    'column': (_('Column'), lambda card: (card.column.position, card.position)),
    'assignee': (_('Assignee'), lambda card: ', '.join(sorted(str(user).lower() for user in card.assignees.all()))),
    'due_date': (_('Due date'), lambda card: card.due_date),
    'updated': (_('Updated'), lambda card: card.updated),
}


def display(query, preference, columns):
    """The values that the template of the selected view needs."""
    cards = []
    for column in columns:
        for card in column.active_cards:
            card.column = column
            cards.append(card)
    if preference.view == View.LIST:
        return display_list(query, cards)
    if preference.view == View.CALENDAR:
        return display_calendar(query, cards)
    if preference.view == View.TIMELINE:
        return display_timeline(query, cards)
    return display_lanes(query, preference, columns, cards) if preference.group else {}


def change_query(query, **values):
    """The address of the same page with other values, which keeps the filters."""
    query = query.copy()
    for name, value in values.items():
        query[name] = value
    return query.urlencode()


def get_filters(query):
    return [(name, query[name]) for name in FILTER_NAMES if query.get(name)]


def display_list(query, cards):
    name = query.get('sort', '')
    is_descending = name.startswith('-')
    name = name.removeprefix('-')
    if name not in SORTS:
        name, is_descending = 'column', False
    key = SORTS[name][1]
    filled = [card for card in cards if key(card) not in (None, '')]
    # Cards without a value stay at the end in both directions.
    ordered = sorted(filled, key=key, reverse=is_descending) + [card for card in cards if key(card) in (None, '')]
    return {
        'list_cards': ordered, 'is_descending': is_descending, 'kept_filters': get_filters(query),
        'list_sorts': [{
            'name': item, 'label': label, 'is_selected': item == name,
            'query': change_query(query, sort=f'-{item}' if item == name and not is_descending else item),
        } for item, (label, item_key) in SORTS.items()],
    }


def parse_start(query, name, default):
    try:
        found = parse_date(query.get(name, ''))
    except ValueError:
        found = None
    # Leaves room for the previous and next periods.
    return found if found and 1900 < found.year < 2200 else default


def display_calendar(query, cards):
    today = timezone.localdate()
    first = parse_start(query, 'month', today).replace(day=1)
    by_date = defaultdict(list)
    for card in cards:
        if card.due_date:
            by_date[card.due_date].append(card)
    first_weekday = (get_format('FIRST_DAY_OF_WEEK') - 1) % 7
    weeks = [[{
        'date': day, 'cards': by_date.get(day, []), 'is_today': day == today, 'is_current_month': day.month == first.month,
    } for day in week] for week in calendar.Calendar(first_weekday).monthdatescalendar(first.year, first.month)]
    return {
        'weeks': weeks, 'period_name': date_format(first, 'YEAR_MONTH_FORMAT'),
        'has_cards': any(day['cards'] for week in weeks for day in week),
        'undated_total': sum(not card.due_date for card in cards),
        'previous_query': change_query(query, month=(first - timedelta(days=1)).replace(day=1)),
        'next_query': change_query(query, month=(first + timedelta(days=32)).replace(day=1)),
        'today_query': change_query(query, month=today.replace(day=1)),
    }


def display_timeline(query, cards):
    today = timezone.localdate()
    days = TIMELINE_WEEKS * 7
    default = today - timedelta(days=today.weekday() + 7)
    start = parse_start(query, 'start', default)
    end = start + timedelta(days=days - 1)
    rows = []
    for card in cards:
        # A card with only one date takes one day.
        dates = [value for value in (card.start_date, card.due_date) if value]
        if not dates or dates[-1] < start or dates[0] > end:
            continue
        left = max((dates[0] - start).days, 0)
        right = min((dates[-1] - start).days, days - 1)
        rows.append({
            'card': card, 'start': dates[0], 'end': dates[-1], 'left': to_percentage(left, days),
            'width': to_percentage(right - left + 1, days), 'bar_end': to_percentage(right + 1, days),
            'space_before': to_percentage(days - left, days),
            'title_place': get_title_place(card.title, left, right + 1, days)})
    rows.sort(key=lambda row: (row['start'], row['end']))
    return {
        'timeline_rows': rows, 'timeline_weeks': [start + timedelta(weeks=week) for week in range(TIMELINE_WEEKS)],
        'today_offset': to_percentage((today - start).days, days) if start <= today <= end else None,
        'period_name': f'{date_format(start, "SHORT_DATE_FORMAT")} - {date_format(end, "SHORT_DATE_FORMAT")}',
        'undated_total': sum(not (card.start_date or card.due_date) for card in cards),
        'previous_query': change_query(query, start=start - timedelta(weeks=TIMELINE_WEEKS // 2)),
        'next_query': change_query(query, start=start + timedelta(weeks=TIMELINE_WEEKS // 2)),
        'today_query': change_query(query, start=default),
    }


def get_title_place(title, left, bar_end, days):
    """The title is inside the bar when it fits, and otherwise on the side with more space."""
    day_width = TIMELINE_MIN_WIDTH / days
    title_width = len(title) * 8 + 20
    if (bar_end - left) * day_width >= title_width or (bar_end - left) * 2 >= days:
        return 'inside'
    return 'after' if days - bar_end >= left else 'before'


def to_percentage(part, total):
    """As text, because a template would use the decimal separator of the language."""
    return f'{100 * part / total:.3f}'


def display_lanes(query, preference, columns, cards):
    """A card with two assignees or labels appears in both groups."""
    if preference.group == Group.ASSIGNEE:
        users = {user for card in cards for user in card.assignees.all()}
        groups = [{'key': str(user.uuid), 'name': str(user), 'user': user} for user in sorted(users, key=str)]
        empty, field = _('Unassigned'), 'assignees'
    elif preference.group == Group.EPIC:
        groups = [{'key': str(epic.uuid), 'name': epic.name, 'color': epic.color} for epic in preference.board.epics.all()]
        empty, field = _('No epic'), 'epic'
    else:
        groups = [{'key': str(label.uuid), 'name': label.name, 'color': label.color}
                  for label in Label.objects.filter(board=preference.board)]
        empty, field = _('No label'), 'labels'
    found = defaultdict(lambda: defaultdict(list))
    for card in cards:
        related = getattr(card, field)
        items = [related] if field == 'epic' else related.all()
        keys = [str(item.uuid) for item in items if item] or ['none']
        for key in keys:
            found[key][card.column.uuid].append(card)
    lanes = []
    for group in [*groups, {'key': 'none', 'name': empty}]:
        cells = found.get(group['key'], {})
        total = sum(len(items) for items in cells.values())
        if total or group['key'] == 'none':
            lanes.append({
                **group, 'total': total, 'columns': [(column, cells.get(column.uuid, [])) for column in columns]})
    selected = next((lane for lane in lanes if lane['key'] == query.get('lane')), lanes[0])
    selected['is_selected'] = True
    return {'lanes': lanes, 'lane_filters': get_filters(query)}
