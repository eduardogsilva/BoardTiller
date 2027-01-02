"""Automations in words, for the list, the form and the activity log."""

from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext

from automations.catalog import ACTIONS, TRIGGERS, WEEKDAYS
from automations.models import Automation
from boards.models import Column, Label
from tenancy.services import get_board_users

CHOICES = {
    'position': {'top': gettext_lazy('at the top'), 'bottom': gettext_lazy('at the bottom')},
    'sort': {
        'due_date': gettext_lazy('by due date'), 'title': gettext_lazy('by title'),
        'newest': gettext_lazy('newest first'), 'oldest': gettext_lazy('oldest first')},
    'recipient': {
        'starter': gettext_lazy('whoever started it'), 'assignees': gettext_lazy('the assignees of the card'),
        'everyone': gettext_lazy('everyone on the board')},
    'due': {
        'overdue': gettext_lazy('Overdue'), 'today': gettext_lazy('Due today'),
        'week': gettext_lazy('Due in the next 7 days'), 'any': gettext_lazy('With a due date'),
        'none': gettext_lazy('Without a due date')},
    'status': {'completed': gettext_lazy('Completed'), 'open': gettext_lazy('Not completed')},
    'author': {'person': gettext_lazy('A person'), 'assistant': gettext_lazy('An assistant'),
               'integration': gettext_lazy('An integration')},
    'every': {
        'day': gettext_lazy('Every day'), 'workday': gettext_lazy('Monday to Friday'),
        'week': gettext_lazy('Every week'), 'month': gettext_lazy('Every month')},
}
WEEKDAY_NAMES = dict(zip(WEEKDAYS, [
    gettext_lazy('Monday'), gettext_lazy('Tuesday'), gettext_lazy('Wednesday'), gettext_lazy('Thursday'),
    gettext_lazy('Friday'), gettext_lazy('Saturday'), gettext_lazy('Sunday')]))


class Names:
    """The names of what the automations of a board mention."""

    def __init__(self, board):
        self.names = {str(item.uuid): item.name for item in Column.objects.filter(board=board)}
        self.names.update({str(item.uuid): item.name for item in Label.objects.filter(board=board)})
        self.names.update({str(user.uuid): str(user) for user in get_board_users(board)})

    def get(self, name, value):
        if value == 'none' and name == 'assignee':
            return _('Nobody')
        choices = CHOICES['recipient'] if name == 'member' else CHOICES.get(name, {})
        if value in choices:
            return str(choices[value])
        if name == 'number':
            return str(value)
        if name in ('title', 'text', 'items'):
            text = ' '.join(value.split())
            return f'"{text[:57]}..."' if len(text) > 60 else f'"{text}"'
        return self.names.get(value, _('no longer available'))


def describe_day(values):
    if values['day'] != 'days':
        return str(WEEKDAY_NAMES[values['day']])
    days = values.get('number', 0)
    return ngettext('in %(count)d day', 'in %(count)d days', days) % {'count': days} if days else _('today')


def describe_option(option, values, names):
    if 'day' in values:
        parts = [describe_day(values)]
    else:
        parts = [names.get(name, values[name]) for name in option.values if name in values]
    return f'{option.label}: {", ".join(parts)}' if parts else str(option.label)


def describe_trigger(automation, names):
    trigger = automation.trigger
    if automation.type == Automation.Type.RULE:
        return describe_option(TRIGGERS[trigger['type']], trigger, names)
    if automation.type == Automation.Type.SCHEDULE:
        text = str(CHOICES['every'][trigger['every']])
        if trigger['every'] == 'week':
            text += f', {WEEKDAY_NAMES[trigger["weekday"]]}'
        elif trigger['every'] == 'month':
            text += ', ' + _('day %(day)d') % {'day': trigger['month_day']}
        return f'{text}, {trigger["time"]}'
    if automation.type == Automation.Type.DUE:
        days = trigger.get('number', 0)
        if trigger['when'] == 'on' or not days:
            text = _('On the due date')
        elif trigger['when'] == 'before':
            text = ngettext('%(count)d day before the due date', '%(count)d days before the due date', days) % {
                'count': days}
        else:
            text = ngettext('%(count)d day after the due date', '%(count)d days after the due date', days) % {
                'count': days}
        return f'{text}, {trigger["time"]}'
    return str(automation.get_type_display())


CONDITION_LABELS = {
    'column': gettext_lazy('Column'), 'label': gettext_lazy('Label'), 'assignee': gettext_lazy('Assignee'),
    'due': gettext_lazy('Due date'), 'status': gettext_lazy('Status'), 'title': gettext_lazy('Title contains'),
    'author': gettext_lazy('Changed by'),
}


def describe_conditions(automation, names):
    return [f'{CONDITION_LABELS[name]}: {names.get(name, value)}' for name, value in automation.conditions.items()]


def describe_actions(automation, names):
    return [describe_option(ACTIONS[values['type']], values, names) for values in automation.actions]
