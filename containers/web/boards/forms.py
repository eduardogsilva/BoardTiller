import json
from decimal import Decimal

from crispy_forms.layout import Column as LayoutColumn
from crispy_forms.layout import Div, Field, Layout, Row
from django import forms
from django.contrib.auth import get_user_model
from django.utils.formats import number_format
from django.utils.translation import gettext_lazy as _

from boards.backgrounds import MAX_SEED
from boards.cell_matching import parse_local_number
from boards.copying import BOARD_TEMPLATES
from boards.models import (
    Board, BoardBackground, BoardPreference, Card, Column, Comment, Epic, Label, Sprint, Table, TableColumn,
)
from boards.services import suggest_color
from boards.table_files import MAX_FILE_SIZE
from core.colors import COLOR_CHOICES, DEFAULT_COLOR
from core.forms import ColorInput, DateInput, HelperMixin
from core.permissions import BOARDS_CREATE
from tenancy.models import Organization
from tenancy.services import get_assignable_users


PLANNING_FIELDS = ('type', 'points', 'epic', 'sprint')


class BoardForm(HelperMixin, forms.ModelForm):
    organization = forms.ModelChoiceField(
        label=_('Organization'), queryset=None, to_field_name='uuid', empty_label=None)
    source = forms.ChoiceField(
        label=_('Start from'), required=False,
        help_text=_('Another board provides its columns, labels, appearance and functions, without its cards.'))

    class Meta:
        model = Board
        fields = ['name', 'organization', 'color', 'description', 'assistant_instructions']
        widgets = {
            'description': forms.Textarea(attrs={'rows': 3}), 'color': ColorInput(),
            'assistant_instructions': forms.Textarea(attrs={'rows': 4})}
        help_texts = {'assistant_instructions': _('Sent to every assistant that reads this board. Supports Markdown.')}

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        organizations = Organization.objects.allowing(user, BOARDS_CREATE)
        if self.instance.pk:
            # A person with the Admin role in the board only cannot move it, but still sees where it is.
            organizations = organizations.filter(tenant=self.instance.tenant) | Organization.objects.filter(
                uuid=self.instance.organization.uuid)
            self.initial['organization'] = self.instance.organization.uuid
        self.fields['organization'].queryset = organizations = organizations.distinct()
        if not self.instance.pk:
            suggestions = {str(organization.uuid): suggest_color(organization) for organization in organizations}
            selected = str(self.initial.get('organization') or next(iter(suggestions), ''))
            self.initial['color'] = suggestions.get(selected, DEFAULT_COLOR)
            self.fields['organization'].widget.attrs['data-suggested-colors'] = json.dumps(suggestions)
            boards = [(str(board.uuid), board.name) for board in Board.objects.accessible_by(user)]
            del self.fields['assistant_instructions']
            self.fields['source'].choices = [*BOARD_TEMPLATES, *([(_('Your boards'), boards)] if boards else [])]
        else:
            del self.fields['source']
        self.helper.layout = Layout(*[
            name for name in ('name', 'source', 'organization', 'color', 'description', 'assistant_instructions') if name in self.fields])


class DuplicateBoardForm(HelperMixin, forms.ModelForm):
    organization = forms.ModelChoiceField(
        label=_('Organization'), queryset=None, to_field_name='uuid', empty_label=None)
    include_cards = forms.BooleanField(
        label=_('Copy the cards'), required=False,
        help_text=_('Comments, attachments and assignees are not copied.'))

    class Meta:
        model = Board
        fields = ['name', 'organization', 'color']
        widgets = {'color': ColorInput()}

    def __init__(self, *args, user, board, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['organization'].queryset = Organization.objects.allowing(user, BOARDS_CREATE).filter(
            tenant=board.tenant).distinct()


class NewColumnForm(HelperMixin, forms.ModelForm):
    class Meta:
        model = Column
        fields = ['name']


class ColumnForm(forms.ModelForm):
    """The short form in the menu of each column."""

    class Meta:
        model = Column
        fields = ['name', 'card_limit']


class DisplayForm(forms.ModelForm):
    class Meta:
        model = BoardPreference
        fields = ['view', 'group', 'timeline_titles', 'timeline_period', 'timeline_before']


class FunctionsForm(HelperMixin, forms.ModelForm):
    backlog_column = forms.ModelChoiceField(
        label=_('Backlog column'), queryset=None, to_field_name='uuid', required=False, empty_label=_('None'),
        help_text=_('Its cards move to the backlog. The other cards start in the first sprint.'))

    class Meta:
        model = Board
        fields = ['mode', 'shows_column_age']
        help_texts = {
            'mode': _('Scrum adds a backlog, sprints, epics and points. No data is lost when the mode changes.'),
            'shows_column_age': _('Displays for how many days each card has been in its column.')}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Only for the first time, because the cards keep their sprints when the mode changes.
        if self.instance.is_scrum or self.instance.sprints.exists():
            del self.fields['backlog_column']
            self.helper.layout = Layout('mode', 'shows_column_age')
            return
        self.fields['mode'].widget.attrs['data-type-select'] = 'true'
        self.fields['backlog_column'].queryset = Column.objects.filter(board=self.instance, archived_at=None)
        self.helper.layout = Layout('mode', Div('backlog_column', data_types='scrum'), 'shows_column_age')


class EpicForm(HelperMixin, forms.ModelForm):
    class Meta:
        model = Epic
        fields = ['name', 'color']
        widgets = {'color': ColorInput()}


class SprintForm(HelperMixin, forms.ModelForm):
    class Meta:
        model = Sprint
        fields = ['name', 'goal', 'start_date', 'end_date']
        widgets = {'goal': forms.Textarea(attrs={'rows': 2}), 'start_date': DateInput(), 'end_date': DateInput()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper.layout = Layout('name', 'goal', Row(
            LayoutColumn('start_date', css_class='col-6'), LayoutColumn('end_date', css_class='col-6')))


class BackgroundForm(forms.Form):
    """The option chosen in the background dialog: a style, with the color, the number or the photo it needs."""

    style = forms.ChoiceField(choices=[('', ''), *BoardBackground.STYLE_CHOICES], required=False)
    color = forms.ChoiceField(choices=COLOR_CHOICES, required=False)
    seed = forms.IntegerField(min_value=0, max_value=MAX_SEED, required=False)
    photo = forms.RegexField(r'^[\w-]{1,64}$', required=False)

    def clean(self):
        values = super().clean()
        style = values.get('style')
        required = {'solid': 'color', 'photo': 'photo'}.get(style, 'seed')
        if style and values.get(required) in (None, ''):
            raise forms.ValidationError(_('Select a background.'))
        return values


class CardForm(HelperMixin, forms.ModelForm):
    labels = forms.ModelMultipleChoiceField(
        label=_('Labels'), queryset=None, to_field_name='uuid', required=False, widget=forms.CheckboxSelectMultiple)
    assignees = forms.ModelMultipleChoiceField(
        label=_('Assignees'), queryset=None, to_field_name='uuid', required=False,
        widget=forms.CheckboxSelectMultiple)
    version = forms.IntegerField(widget=forms.HiddenInput, required=False)

    class Meta:
        model = Card
        fields = ['title', 'description', 'start_date', 'due_date', 'labels', 'assignees']
        widgets = {
            'description': forms.Textarea(attrs={'rows': 6}), 'start_date': DateInput(), 'due_date': DateInput(),
        }
        help_texts = {'description': _('Supports Markdown.')}

    def __init__(self, *args, board, only=None, **kwargs):
        """With only, the form has just these fields, to change them in the page of the card."""
        super().__init__(*args, **kwargs)
        self.fields['labels'].queryset = Label.objects.filter(board=board)
        users = get_assignable_users(board)
        self.fields['assignees'].queryset = get_user_model().objects.filter(uuid__in=[user.uuid for user in users])
        if self.instance.pk:
            self.initial['version'] = self.instance.version
            self.initial['labels'] = [label.uuid for label in self.instance.labels.all()]
            self.initial['assignees'] = [user.uuid for user in self.instance.assignees.all()]
        fields = ['title', Field('description'), Row(
            LayoutColumn('start_date', css_class='col-6'), LayoutColumn('due_date', css_class='col-6'))]
        relations = [LayoutColumn('assignees', css_class='col-sm-6')]
        if self.fields['labels'].queryset.exists():
            relations.append(LayoutColumn('labels', css_class='col-sm-6'))
        if board.is_scrum:
            self.add_scrum_fields(board, fields)
        self.helper.layout = Layout(*fields, Row(*relations), 'version')
        if only:
            self.fields = {name: field for name, field in self.fields.items() if name in only}

    def planning_fields(self):
        return [(name, self[name]) for name in PLANNING_FIELDS]

    def add_scrum_fields(self, board, fields):
        for name in ('type', 'points'):
            self.fields[name] = Card._meta.get_field(name).formfield()
            self.initial[name] = getattr(self.instance, name)
        self.fields['points'] = forms.TypedChoiceField(
            label=_('Points'), choices=[('', _('Not estimated')), *((value, value) for value in Card.POINTS)],
            coerce=int, empty_value=None, required=False)
        sprints = board.sprints.exclude(status=Sprint.Status.COMPLETED)
        if self.instance.sprint:
            sprints = sprints | board.sprints.filter(uuid=self.instance.sprint.uuid)
        for name, label, queryset, empty in (
                ('epic', _('Epic'), board.epics.all(), _('None')), ('sprint', _('Sprint'), sprints, _('Backlog'))):
            self.fields[name] = forms.ModelChoiceField(
                label=label, queryset=queryset, to_field_name='uuid', required=False, empty_label=empty)
            related = getattr(self.instance, name)
            self.initial[name] = related.uuid if related else None
        fields.append(Row(*(
            LayoutColumn(name, css_class='col-6') for name in PLANNING_FIELDS)))


class LabelForm(HelperMixin, forms.ModelForm):
    class Meta:
        model = Label
        fields = ['name', 'color']
        widgets = {'color': ColorInput()}


class CommentForm(HelperMixin, forms.ModelForm):
    class Meta:
        model = Comment
        fields = ['text']
        widgets = {'text': forms.Textarea(attrs={'rows': 5})}
        help_texts = {'text': _('Supports Markdown.')}


class DueFilter:
    OVERDUE = 'overdue'
    WEEK = 'week'
    NONE = 'none'
    CHOICES = [(OVERDUE, _('Overdue')), (WEEK, _('Next 7 days')), (NONE, _('No due date'))]


class BoardFilterForm(forms.Form):
    q = forms.CharField(label=_('Search cards'), required=False, max_length=100)
    label = forms.ModelChoiceField(
        label=_('Label'), queryset=None, to_field_name='uuid', required=False, empty_label=_('All labels'))
    assignee = forms.ModelChoiceField(
        label=_('Assignee'), queryset=None, to_field_name='uuid', required=False, empty_label=_('All assignees'))
    due = forms.ChoiceField(label=_('Due date'), required=False, choices=[('', _('Any due date'))] + DueFilter.CHOICES)
    decision = forms.ChoiceField(
        label=_('Decision'), required=False,
        choices=[('', _('All cards')), ('pending', _('Waiting for a decision'))])

    def __init__(self, *args, board, users, **kwargs):
        super().__init__(*args, **kwargs)
        if board.is_scrum:
            self.fields['epic'] = forms.ModelChoiceField(
                label=_('Epic'), queryset=board.epics.all(), to_field_name='uuid', required=False,
                empty_label=_('All epics'))
        self.fields['label'].queryset = Label.objects.filter(board=board)
        self.fields['assignee'].queryset = get_user_model().objects.filter(uuid__in=[user.uuid for user in users])


class TableForm(HelperMixin, forms.ModelForm):
    title_column = forms.ModelChoiceField(
        label=_('Title column'), queryset=None, to_field_name='uuid', empty_label=None,
        help_text=_('Identifies each row. It stays fixed while the table scrolls and is not part of the summaries.'))

    class Meta:
        model = Table
        fields = ['title_column', 'show_row_summary']
        labels = {'show_row_summary': _('Show row summary')}
        help_texts = {
            'show_row_summary': _('Adds a column with the sum of the numbers and the count of the checkboxes.')}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['title_column'].queryset = self.instance.columns.all()
        if self.instance.title_column:
            self.initial['title_column'] = self.instance.title_column.uuid


class TableColumnForm(HelperMixin, forms.ModelForm):
    options = forms.CharField(
        label=_('Options'), required=False, widget=forms.Textarea(attrs={'rows': 4}),
        help_text=_('One option per line.'))

    class Meta:
        model = TableColumn
        fields = ['name', 'type', 'options', 'decimal_places', 'symbol', 'summary', 'in_row_summary', 'is_hidden']
        labels = {'in_row_summary': _('Include in the row summary'), 'is_hidden': _('Hide in the card')}
        help_texts = {
            'symbol': _('Currency or unit, such as $ or kg.'),
            'summary': _('Displayed at the end of the table.'),
            'is_hidden': _('The values are kept, count in the row summary and can be found by a search.'),
        }

    def __init__(self, *args, can_hide=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial['options'] = '\n'.join(self.instance.options)
        self.fields['decimal_places'].required = False
        self.fields['summary'].choices = [('', _('None')), *TableColumn.SUMMARY_CHOICES]
        # The script of the page displays only what applies to the selected type.
        self.fields['type'].widget.attrs['data-type-select'] = 'true'
        self.fields['summary'].widget.attrs['data-summaries'] = json.dumps(TableColumn.SUMMARIES)
        self.helper.layout = Layout(
            Row(LayoutColumn('name', css_class='col-sm-7'), LayoutColumn('type', css_class='col-sm-5')),
            Div('options', data_types='option'),
            Div(Row(LayoutColumn('decimal_places', css_class='col-6'), LayoutColumn('symbol', css_class='col-6')),
                data_types='number'),
            Div('summary', data_types='number date option checkbox'),
            Div('in_row_summary', data_types='number checkbox'),
            *(['is_hidden'] if can_hide else []),
        )
        if not can_hide:
            del self.fields['is_hidden']

    def clean(self):
        values = super().clean()
        values['options'] = values.get('options', '').splitlines()
        values['decimal_places'] = values.get('decimal_places') or 0
        return values


class DecisionForm(HelperMixin, forms.ModelForm):
    class Meta:
        model = Card
        fields = ['decision_request']
        labels = {'decision_request': _('Question')}
        help_texts = {'decision_request': _('The people who follow this card are notified. Leave it empty to withdraw.')}
        widgets = {'decision_request': forms.Textarea(attrs={'rows': 3})}


class NewCardForm(HelperMixin, forms.ModelForm):
    column = forms.ModelChoiceField(
        label=_('Column'), queryset=None, to_field_name='uuid', empty_label=None)

    class Meta:
        model = Card
        fields = ['title', 'column', 'start_date', 'due_date']
        widgets = {'start_date': DateInput(), 'due_date': DateInput()}

    def __init__(self, *args, columns, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['column'].queryset = columns
        self.helper.layout = Layout('title', 'column', Row(
            LayoutColumn('start_date', css_class='col-6'), LayoutColumn('due_date', css_class='col-6')))


class TableImportForm(HelperMixin, forms.Form):
    text = forms.CharField(
        label=_('Rows'), required=False, strip=False, max_length=MAX_FILE_SIZE,
        widget=forms.Textarea(attrs={'rows': 8, 'class': 'font-monospace'}),
        help_text=_('Copy the cells in the spreadsheet and paste them here.'))
    file = forms.FileField(
        label=_('CSV file'), required=False, widget=forms.FileInput(attrs={'accept': '.csv,.tsv,.txt,text/csv'}))
    has_header = forms.BooleanField(
        label=_('The first row has the column names'), required=False, initial=True)
    creates_columns = forms.BooleanField(label=_('Create missing columns'), required=False, initial=True)

    def __init__(self, *args, column_names, has_hidden, **kwargs):
        super().__init__(*args, **kwargs)
        help_text = _('Otherwise, the cells follow this order: %(names)s.') % {'names': ', '.join(column_names)}
        if has_hidden:
            help_text = f'{help_text} {_("Hidden columns are not filled in.")}'
        self.fields['has_header'].help_text = help_text


class TableRowForm(HelperMixin, forms.Form):
    """One field for each column. The values are checked by the service, as in the API."""

    version = forms.IntegerField(widget=forms.HiddenInput, required=False)

    def __init__(self, *args, columns, row=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.columns = columns
        values = row.values if row else {}
        self.initial['version'] = row.version if row else None
        for column in columns:
            name = self.get_field_name(column)
            self.fields[name] = self.build_field(column)
            value = values.get(column.key)
            if value and column.type == TableColumn.NUMBER:
                value = number_format(Decimal(value), column.decimal_places)
            self.initial[name] = value
        self.helper.layout = Layout(*self.fields)

    @staticmethod
    def get_field_name(column):
        return f'cell-{column.key}'

    def build_field(self, column):
        options = {'label': column.name, 'required': False}
        if column.type == TableColumn.CHECKBOX:
            return forms.BooleanField(**options)
        if column.type == TableColumn.DATE:
            return forms.DateField(widget=DateInput(), **options)
        if column.type == TableColumn.OPTION:
            return forms.ChoiceField(choices=[('', ''), *((option, option) for option in column.options)], **options)
        if column.type == TableColumn.NUMBER:
            if column.symbol:
                options['label'] = f'{column.name} ({column.symbol})'
            return forms.CharField(widget=forms.TextInput(
                attrs={'inputmode': 'decimal', 'autocomplete': 'off'}), **options)
        if column.type == TableColumn.LINK:
            return forms.CharField(widget=forms.URLInput(), **options)
        return forms.CharField(widget=forms.Textarea(attrs={'rows': 1, 'class': 'cell-input'}), **options)

    def get_values(self):
        values = {}
        for column in self.columns:
            value = self.cleaned_data[self.get_field_name(column)]
            if column.type == TableColumn.NUMBER:
                value = parse_local_number(value)
            elif column.type == TableColumn.DATE and value:
                value = value.isoformat()
            values[column.name] = value
        return values

    def add_service_errors(self, error):
        if not hasattr(error, 'error_dict'):
            self.add_error(None, error)
            return
        names = {column.name: self.get_field_name(column) for column in self.columns}
        for name, errors in error.error_dict.items():
            self.add_error(names.get(name), errors)
