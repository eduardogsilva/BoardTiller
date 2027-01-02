from django import forms
from django.forms import BaseFormSet, formset_factory
from django.utils.translation import gettext_lazy as _

from automations.catalog import ACTIONS, TRIGGERS, WEEKDAYS
from automations.describe import CHOICES, WEEKDAY_NAMES
from automations.models import Automation
from boards.models import Board, Column, Label
from core.forms import HelperMixin
from core.permissions import AUTOMATIONS_MANAGE
from tenancy.services import get_assignable_users, get_board_users

MAX_ACTIONS = 20
NONE = [('', _('Any'))]
SELECT = [('', _('Select'))]


def group_options(options):
    """Choices of a select, in groups."""
    groups = {}
    for name, option in options.items():
        groups.setdefault(str(option.group), []).append((name, option.label))
    return list(groups.items())


def get_types(options, value):
    return ' '.join(name for name, option in options.items() if value in option.values)


class BoardChoices:
    def __init__(self, board):
        self.columns = [(str(item.uuid), item.name) for item in Column.objects.filter(board=board, archived_at=None)]
        self.labels = [(str(item.uuid), item.name) for item in Label.objects.filter(board=board)]
        users = get_board_users(board)
        self.authors = [(str(user.uuid), str(user)) for user in users]
        self.members = [(str(user.uuid), str(user)) for user in get_assignable_users(board)]
        self.people = [(str(user.uuid), str(user)) for user in users if user.is_person]


class StyledForm(forms.Form):
    """The type of each control, and which options display each field."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.style()

    def style(self):
        for field in self.fields.values():
            widget = field.widget
            widget.attrs.setdefault('class', 'form-select' if isinstance(widget, forms.Select) else 'form-control')

    def get_values(self, names):
        """The filled-in values, as they are stored."""
        return {name: self.cleaned_data[name] for name in names if self.cleaned_data.get(name) not in (None, '')}

    def require(self, names):
        for name in names:
            if self.cleaned_data.get(name) in (None, '') and name not in self.errors:
                self.add_error(name, self.fields[name].error_messages['required'])


def select(label, choices):
    return forms.ChoiceField(label=label, choices=choices, required=False)


class RuleForm(StyledForm):
    def __init__(self, choices, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields.update({
            'type': forms.ChoiceField(label=_('When'), choices=[*SELECT, *group_options(TRIGGERS)]),
            'column': select(_('Column'), NONE + choices.columns),
            'label': select(_('Label'), NONE + choices.labels),
            'member': select(_('Member'), NONE + choices.members),
            'number': forms.IntegerField(label=_('Maximum number of cards'), min_value=0, max_value=1000, required=False),
        })
        for name in ('column', 'label', 'member', 'number'):
            self.fields[name].types = get_types(TRIGGERS, name)
        self.fields['type'].widget.attrs['data-type-select'] = 'true'
        self.style()

    def clean(self):
        option = TRIGGERS.get(self.cleaned_data.get('type'))
        if option:
            self.require(option.required)
        return self.cleaned_data

    def get_trigger(self):
        name = self.cleaned_data['type']
        return {'type': name, **self.get_values(TRIGGERS[name].values)}


class ScheduleForm(StyledForm):
    every = forms.ChoiceField(label=_('Frequency'), choices=list(CHOICES['every'].items()))
    weekday = forms.ChoiceField(label=_('Weekday'), choices=list(WEEKDAY_NAMES.items()), required=False)
    month_day = forms.IntegerField(
        label=_('Day of the month'), min_value=1, max_value=31, required=False, initial=1,
        help_text=_('Shorter months use their last day.'))
    time = forms.TimeField(label=_('Time'), widget=forms.TimeInput(format='%H:%M', attrs={'type': 'time'}))

    def __init__(self, choices, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['every'].widget.attrs['data-type-select'] = 'true'
        self.fields['weekday'].types = 'week'
        self.fields['month_day'].types = 'month'

    def clean(self):
        self.require({'week': ['weekday'], 'month': ['month_day']}.get(self.cleaned_data.get('every'), []))
        return self.cleaned_data

    def get_trigger(self):
        every = self.cleaned_data['every']
        names = {'week': ['weekday'], 'month': ['month_day']}.get(every, [])
        return {'every': every, 'time': f'{self.cleaned_data["time"]:%H:%M}', **self.get_values(names)}


class DueForm(StyledForm):
    when = forms.ChoiceField(label=_('When'), choices=[
        ('before', _('Before the due date')), ('on', _('On the due date')), ('after', _('After the due date'))])
    number = forms.IntegerField(label=_('Days'), min_value=1, max_value=365, required=False, initial=1)
    time = forms.TimeField(label=_('Time'), widget=forms.TimeInput(format='%H:%M', attrs={'type': 'time'}))

    def __init__(self, choices, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['when'].widget.attrs['data-type-select'] = 'true'
        self.fields['number'].types = 'before after'

    def clean(self):
        if self.cleaned_data.get('when') in ('before', 'after'):
            self.require(['number'])
        return self.cleaned_data

    def get_trigger(self):
        when = self.cleaned_data['when']
        return {'when': when, 'time': f'{self.cleaned_data["time"]:%H:%M}',
                **self.get_values([] if when == 'on' else ['number'])}


class ButtonForm(StyledForm):
    """Buttons have nothing to configure besides their name."""

    def __init__(self, choices, *args, **kwargs):
        super().__init__(*args, **kwargs)

    def get_trigger(self):
        return {}


class NameForm(StyledForm):
    name = forms.CharField(label=_('Name'), max_length=100)


class ConditionForm(StyledForm):
    def __init__(self, choices, has_author, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields.update({
            'column': select(_('Column'), NONE + choices.columns),
            'label': select(_('Label'), NONE + choices.labels),
            'assignee': select(_('Assignee'), [*NONE, ('none', _('Nobody')), *choices.members]),
            'due': select(_('Due date'), NONE + list(CHOICES['due'].items())),
            'status': select(_('Status'), NONE + list(CHOICES['status'].items())),
            'title': forms.CharField(label=_('Title contains'), max_length=100, required=False),
        })
        if has_author:
            self.fields['author'] = select(
                _('Changed by'), [*NONE, *CHOICES['author'].items(), *choices.authors])
        self.style()

    def get_conditions(self):
        return self.get_values(self.fields)


class ActionForm(StyledForm):
    def __init__(self, *args, choices, **kwargs):
        super().__init__(*args, **kwargs)
        starter = [('starter', _('Whoever started it'))]
        days = [('days', _('Number of days from today')), *(
            (name, _('Next %(weekday)s') % {'weekday': WEEKDAY_NAMES[name]}) for name in WEEKDAYS)]
        self.fields.update({
            'type': forms.ChoiceField(label=_('Action'), choices=[*SELECT, *group_options(ACTIONS)]),
            'column': select(_('Column'), SELECT + choices.columns),
            'target': select(_('Destination column'), SELECT + choices.columns),
            'position': select(_('Position'), [('bottom', _('Bottom')), ('top', _('Top'))]),
            'sort': select(_('Order'), list(CHOICES['sort'].items())),
            'label': select(_('Label'), [('', _('All labels')), *choices.labels]),
            'member': select(_('Member'), [('', _('Everyone')), *starter, *choices.members]),
            'recipient': select(_('Recipients'), [
                *starter, ('assignees', _('Assignees of the card')), ('everyone', _('Everyone on the board')),
                *choices.people]),
            'day': select(_('Date'), days),
            'number': forms.IntegerField(label=_('Days'), min_value=-365, max_value=365, required=False),
            'title': forms.CharField(label=_('Title'), max_length=250, required=False),
            'text': forms.CharField(
                label=_('Text'), max_length=5000, required=False, widget=forms.Textarea(attrs={'rows': 3})),
            'items': forms.CharField(
                label=_('Items'), max_length=5000, required=False, widget=forms.Textarea(attrs={'rows': 3}),
                help_text=_('One item per line.')),
        })
        for name, field in self.fields.items():
            if name != 'type':
                field.types = get_types(ACTIONS, name)
        self.fields['type'].widget.attrs['data-type-select'] = 'true'
        self.style()

    def clean(self):
        option = ACTIONS.get(self.cleaned_data.get('type'))
        if option:
            self.require(option.required)
        return self.cleaned_data

    def get_action(self):
        name = self.cleaned_data['type']
        values = self.get_values(ACTIONS[name].values)
        if values.get('day') not in (None, 'days'):
            values.pop('number', None)
        return {'type': name, **values}


class BaseActionFormSet(BaseFormSet):
    def clean(self):
        if any(self.errors):
            return
        if not any(form.cleaned_data.get('type') for form in self.forms):
            raise forms.ValidationError(_('Add at least one action.'))

    def get_actions(self):
        return [form.get_action() for form in self.forms]


ActionFormSet = formset_factory(
    ActionForm, formset=BaseActionFormSet, extra=0, min_num=1, max_num=MAX_ACTIONS, validate_max=True,
    absolute_max=MAX_ACTIONS + 1)
TRIGGER_FORMS = {
    Automation.Type.RULE: RuleForm, Automation.Type.SCHEDULE: ScheduleForm, Automation.Type.DUE: DueForm,
    Automation.Type.CARD_BUTTON: ButtonForm, Automation.Type.BOARD_BUTTON: ButtonForm,
}


class DuplicateAutomationForm(HelperMixin, forms.Form):
    board = forms.ModelChoiceField(
        label=_('Board'), queryset=None, to_field_name='uuid', empty_label=None,
        help_text=_('Columns and labels with the same names are used in the selected board.'))

    def __init__(self, *args, user, automation, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['board'].queryset = Board.objects.allowing(user, AUTOMATIONS_MANAGE).filter(
            tenant=automation.tenant).distinct()
        self.initial['board'] = automation.board.uuid


class AutomationForms:
    """The parts of the page of an automation, which are validated and saved together."""

    def __init__(self, board, type, data=None, initial=None):
        initial = initial or {}
        choices = BoardChoices(board)
        self.type = type
        self.name = NameForm(data, initial={'name': initial.get('name', '')}, auto_id='%s')
        self.trigger = TRIGGER_FORMS[type](choices, data, prefix='trigger', initial=initial.get('trigger'))
        self.conditions = ConditionForm(
            choices, type == Automation.Type.RULE, data, prefix='conditions', initial=initial.get('conditions'))
        self.actions = ActionFormSet(
            data, prefix='actions', initial=initial.get('actions'), form_kwargs={'choices': choices})
        if initial.get('actions') and data is None:
            self.actions.min_num = 0

    def is_valid(self):
        is_valid = all([part.is_valid() for part in (self.name, self.trigger, self.conditions, self.actions)])
        return is_valid and self.check_cards()

    def can_preview(self):
        """The name is not necessary to see the affected cards."""
        return all([part.is_valid() for part in (self.trigger, self.conditions, self.actions)])

    def check_cards(self):
        """A trigger about a column has no card, so the actions that change a card would do nothing."""
        trigger = self.trigger.get_trigger()
        if self.type != Automation.Type.RULE or TRIGGERS[trigger['type']].has_card:
            return True
        is_valid = True
        for form in self.actions.forms:
            if ACTIONS[form.cleaned_data['type']].has_card:
                form.add_error('type', _('The selected trigger has no card for this action.'))
                is_valid = False
        return is_valid

    def get_values(self):
        return {
            'name': self.name.cleaned_data['name'], 'trigger': self.trigger.get_trigger(),
            'conditions': self.conditions.get_conditions(), 'actions': self.actions.get_actions(),
        }
