from ipaddress import ip_network
from urllib.parse import urlsplit

from crispy_forms.layout import Column, Layout, Row
from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from boards.models import Column as BoardColumn
from core.colors import COLOR_CHOICES, DEFAULT_COLOR
from core.forms import DateInput, HelperMixin
from integrations.catalog import ACTIONS_REQUIRING_READ, PERMISSION_HELP, BoardPermission, ColumnAction, WebhookEvent

MAX_ADDRESSES = 50


class IntegrationForm(HelperMixin, forms.Form):
    """The data and the permissions of an integration, with one field for the actions of each column."""

    name = forms.CharField(label=_('Name'), max_length=80, help_text=_('Displayed on cards, comments and history.'))
    description = forms.CharField(
        label=_('Description'), max_length=200, required=False,
        help_text=_('Optional. Example: Contact form of the website.'))
    color = forms.ChoiceField(label=_('Avatar color'), choices=COLOR_CHOICES, initial=DEFAULT_COLOR)
    expires_at = forms.DateField(
        label=_('Expiration date'), required=False, widget=DateInput(),
        help_text=_('Optional. The key is valid through this date.'))
    allowed_addresses = forms.CharField(
        label=_('Allowed IP addresses'), required=False, max_length=3000, widget=forms.Textarea(attrs={'rows': 3}),
        help_text=_('Optional. One address or network per line. Example: 192.0.2.10 or 192.0.2.0/24.'))
    permissions = forms.MultipleChoiceField(
        label=_('Board permissions'), choices=BoardPermission, required=False, widget=forms.CheckboxSelectMultiple)

    def __init__(self, *args, board, integration=None, **kwargs):
        initial = {}
        grants = {}
        if integration:
            grants = {grant.column: grant.actions for grant in integration.column_grants.select_related('column')}
            initial = {
                'name': integration.user.name, 'color': integration.user.color,
                'description': integration.description, 'expires_at': integration.expires_at,
                'allowed_addresses': '\n'.join(integration.allowed_addresses),
                'permissions': integration.permissions,
            }
        super().__init__(*args, initial=initial, **kwargs)
        self.previous_expiration = integration.expires_at if integration else None
        self.columns = {}
        for column in BoardColumn.objects.filter(board=board, archived_at=None):
            name = f'column_{column.uuid}'
            self.columns[name] = column
            self.fields[name] = forms.MultipleChoiceField(
                label=column.name, choices=ColumnAction, required=False, initial=grants.get(column, []))
        self.helper.layout = Layout(
            'name', 'description', Row(Column('color', css_class='col-sm-6'), Column('expires_at', css_class='col-sm-6')),
            'allowed_addresses')

    def get_permissions(self):
        selected = self['permissions'].value() or []
        return [{'value': value, 'label': label, 'help': PERMISSION_HELP[value], 'is_checked': value in selected}
                for value, label in BoardPermission.choices]

    def get_grid(self):
        """One row for each column of the board, with one checkbox for each action."""
        return {'actions': ColumnAction.choices, 'rows': [{
            'name': name, 'column': column, 'errors': self.errors.get(name, []),
            'cells': [{
                'value': value, 'label': label, 'is_checked': value in (self[name].value() or []),
            } for value, label in ColumnAction.choices],
        } for name, column in self.columns.items()]}

    def clean(self):
        cleaned_data = super().clean()
        expires_at = cleaned_data.get('expires_at')
        if expires_at and expires_at < timezone.localdate() and expires_at != self.previous_expiration:
            self.add_error('expires_at', _('Select today or a later date.'))
        addresses = []
        for line in cleaned_data.get('allowed_addresses', '').splitlines():
            if not line.strip():
                continue
            try:
                address = str(ip_network(line.strip(), strict=False))
            except ValueError:
                self.add_error('allowed_addresses', forms.ValidationError(
                    _('Invalid address: %(address)s'), params={'address': line.strip()[:50]}))
                break
            if address not in addresses:
                addresses.append(address)
        if len(addresses) > MAX_ADDRESSES:
            self.add_error('allowed_addresses', forms.ValidationError(
                _('Enter up to %(count)d addresses.'), params={'count': MAX_ADDRESSES}))
        cleaned_data['allowed_addresses'] = addresses
        cleaned_data['grants'] = {}
        for name, column in self.columns.items():
            actions = cleaned_data.get(name, [])
            if ColumnAction.READ not in actions and any(action in actions for action in ACTIONS_REQUIRING_READ):
                self.add_error(name, _('Edit and Move out require Read.'))
            cleaned_data['grants'][column] = actions
        return cleaned_data

    def get_values(self):
        return {name: self.cleaned_data[name] for name in (
            'name', 'description', 'color', 'expires_at', 'allowed_addresses', 'permissions', 'grants')}


class WebhookForm(HelperMixin, forms.Form):
    url = forms.URLField(
        label=_('Address'), max_length=500, required=False, assume_scheme='https',
        widget=forms.URLInput(attrs={'placeholder': 'https://example.com/webhook'}),
        help_text=_('Requires HTTPS and a public address. Leave empty to remove the webhook.'))
    events = forms.MultipleChoiceField(
        label=_('Events'), choices=WebhookEvent, required=False, widget=forms.CheckboxSelectMultiple,
        help_text=_('Sent only for cards in columns with Read.'))

    def clean(self):
        cleaned_data = super().clean()
        url = cleaned_data.get('url')
        if url:
            parts = urlsplit(url)
            if parts.scheme != 'https' or parts.username or parts.password:
                self.add_error('url', _('Enter an address that starts with https:// and has no user name or password.'))
            if not cleaned_data.get('events') and 'events' not in self.errors:
                self.add_error('events', _('Select at least one event.'))
        return cleaned_data
