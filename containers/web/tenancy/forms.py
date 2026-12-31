from django import forms
from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _

from accounts.services import needs_verification
from core.forms import HelperMixin
from core.permissions import RoleChoices
from tenancy.models import Organization
from tenancy.services import get_organization_assistants

User = get_user_model()


class OrganizationForm(HelperMixin, forms.ModelForm):
    class Meta:
        model = Organization
        fields = ['name']


class InvitationForm(HelperMixin, forms.Form):
    email = forms.EmailField(label=_('Email address'), widget=forms.EmailInput(attrs={'autocomplete': 'off'}))
    role = forms.ChoiceField(label=_('Role'), choices=RoleChoices, initial=RoleChoices.EDITOR)

    def __init__(self, *args, scope=None, **kwargs):
        # The sharing dialog has another form with a role.
        super().__init__(*args, auto_id='id_invitation_%s', **kwargs)
        if scope is None:
            del self.fields['role']


class ShareForm(HelperMixin, forms.Form):
    """Gives a role to a person, found by username, or to an assistant of the organization."""

    username = forms.CharField(label=_('Username'), required=False, max_length=150)
    assistant = forms.ModelChoiceField(
        label=_('Assistant'), queryset=None, required=False, to_field_name='uuid', empty_label=_('Select an assistant'))
    role = forms.ChoiceField(label=_('Role'), choices=RoleChoices, initial=RoleChoices.EDITOR)

    def __init__(self, *args, scope, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['assistant'].queryset = get_organization_assistants(scope)
        self.fields['username'].widget.attrs.update({'autocapitalize': 'none', 'autocomplete': 'off'})
        self.has_assistants = self.fields['assistant'].queryset.exists()

    def clean(self):
        cleaned_data = super().clean()
        username = (cleaned_data.get('username') or '').strip().lower()
        assistant = cleaned_data.get('assistant')
        if bool(username) == bool(assistant):
            if not self.errors:
                raise forms.ValidationError(_('Enter a username or select an assistant.'))
            return cleaned_data
        if assistant:
            cleaned_data['user'] = assistant.user
            return cleaned_data
        cleaned_data['user'] = User.objects.filter(
            username=username, kind=User.Kind.PERSON, is_active=True).first()
        # An unverified account may be using the address of someone else.
        if cleaned_data['user'] is None or needs_verification(cleaned_data['user']):
            self.add_error('username', _('User not found.'))
        return cleaned_data
