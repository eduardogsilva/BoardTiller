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
TITLE_ICONS = [
    (BoardPreference.TimelineTitles.BARS, BoardPreference.TimelineTitles.BARS.label, 'ti-timeline'),
    (BoardPreference.TimelineTitles.COLUMN, BoardPreference.TimelineTitles.COLUMN.label, 'ti-layout-sidebar'),
]
VIEW_ICONS = [
    (View.BOARD, View.BOARD.label, 'ti-layout-kanban'), (View.LIST, View.LIST.label, 'ti-list'),
    (View.CALENDAR, View.CALENDAR.label, 'ti-calendar'), (View.TIMELINE, View.TIMELINE.label, 'ti-timeline'),
]
FILTER_NAMES = ['q', 'label', 'assignee', 'due', 'epic']
Period = BoardPreference.TimelinePeriod
TIMELINE_DAYS = {Period.FOUR_WEEKS: 28, Period.EIGHT_WEEKS: 56, Period.SIX_MONTHS: 182, Period.ONE_YEAR: 364}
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
        return display_timeline(query, preference, cards)
    return display_lanes(query, preference, columns, cards) if preference.group else {}


def change_query(query, **values):
    """The address of the same page with other values, which keeps the filters. None removes a value."""
    query = query.copy()
    for name, value in values.items():
        query.pop(name, None)
        if value is not None:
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


def display_timeline(query, preference, cards):
    today = timezone.localdate()
    days = TIMELINE_DAYS[preference.timeline_period]
    selected = parse_start(query, 'date', today)
    # The selected date is always inside the period.
    start = selected - timedelta(days=min(round(days * preference.timeline_before / 100), days - 1))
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
            'width': to_percentage(right - left + 1, days),
            # Where the title is displayed when it does not fit inside the bar: on the side with more space.
            'title_side': 'after' if days - right - 1 >= left else 'before'})
    rows.sort(key=lambda row: (row['start'], row['end']))
    return {
        'title_options': TITLE_ICONS, 'period_options': Period.choices,
        'timeline_rows': rows, 'timeline_marks': get_marks(start, days, days > 100),
        'today_offset': to_percentage((today - start).days, days) if start <= today <= end else None,
        'selected_date': selected,
        'selected_offset': to_percentage((selected - start).days, days) if selected != today else None,
        'after_percentage': 100 - preference.timeline_before,
        'period_name': f'{date_format(start, "SHORT_DATE_FORMAT")} - {date_format(end, "SHORT_DATE_FORMAT")}',
        'undated_total': sum(not (card.start_date or card.due_date) for card in cards),
        'previous_query': change_query(query, date=selected - timedelta(days=days // 2)),
        'next_query': change_query(query, date=selected + timedelta(days=days // 2)),
        'today_query': change_query(query, date=None),
    }


def get_marks(start, days, is_monthly):
    """The first day of each week or month, with the space until the next one."""
    dates = [start + timedelta(days=day) for day in range(days)]
    marks = [value for value in dates if (value.day == 1 if is_monthly else value.weekday() == 0)]
    # The first part of the period is named only when there is space for its name.
    if (marks[0] - start).days >= (20 if is_monthly else 5):
        marks.insert(0, start)
    ends = [*marks[1:], start + timedelta(days=days)]
    return [{
        'name': date_format(value, 'M Y' if is_monthly else 'SHORT_DATE_FORMAT'),
        'left': to_percentage((value - start).days, days), 'width': to_percentage((next_value - value).days, days),
    } for value, next_value in zip(marks, ends)]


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
