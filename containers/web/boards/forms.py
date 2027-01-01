import json

from crispy_forms.layout import Column as LayoutColumn
from crispy_forms.layout import Field, Layout, Row
from django import forms
from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _

from boards.backgrounds import MAX_SEED
from boards.models import Board, BoardBackground, Card, Comment, Label
from boards.services import suggest_color
from core.colors import COLOR_CHOICES, DEFAULT_COLOR
from core.forms import DateInput, HelperMixin
from core.permissions import BOARDS_CREATE
from tenancy.models import Organization
from tenancy.services import get_board_users


class BoardForm(HelperMixin, forms.ModelForm):
    organization = forms.ModelChoiceField(
        label=_('Organization'), queryset=None, to_field_name='uuid', empty_label=None)

    class Meta:
        model = Board
        fields = ['name', 'organization', 'color', 'description']
        widgets = {'description': forms.Textarea(attrs={'rows': 3})}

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
        self.helper.layout = Layout(
            'name', Row(LayoutColumn('organization', css_class='col-md-6'), LayoutColumn('color', css_class='col-md-6')),
            'description',
        )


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

    def __init__(self, *args, board, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['labels'].queryset = Label.objects.filter(board=board)
        users = get_board_users(board)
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
        self.helper.layout = Layout(*fields, Row(*relations), 'version')


class LabelForm(HelperMixin, forms.ModelForm):
    class Meta:
        model = Label
        fields = ['name', 'color']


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

    def __init__(self, *args, board, users, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['label'].queryset = Label.objects.filter(board=board)
        self.fields['assignee'].queryset = get_user_model().objects.filter(uuid__in=[user.uuid for user in users])
