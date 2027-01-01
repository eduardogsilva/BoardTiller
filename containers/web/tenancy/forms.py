from django import forms
from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _

from accounts.services import needs_verification
from core.forms import HelperMixin
from core.permissions import RoleChoices
from tenancy.models import Organization, RoleAssignment
from tenancy.services import get_scope_filter, get_shareable_assistants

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
    """Gives a role to a person, found by username."""

    username = forms.CharField(label=_('Username'), max_length=150)
    role = forms.ChoiceField(label=_('Role'), choices=RoleChoices, initial=RoleChoices.EDITOR)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].widget.attrs.update({'autocapitalize': 'none', 'autocomplete': 'off'})

    def clean_username(self):
        username = self.cleaned_data['username'].strip().lower()
        user = User.objects.filter(username=username, kind=User.Kind.PERSON, is_active=True).first()
        # An unverified account may be using the address of someone else.
        if user is None or needs_verification(user):
            raise forms.ValidationError(_('User not found.'))
        self.cleaned_data['user'] = user
        return username


class TransferForm(ShareForm):
    """Finds the new owner of an organization by username."""

    role = None


class ShareAssistantForm(HelperMixin, forms.Form):
    """Gives a role to an assistant that does not have one in the organization or board."""

    assistant = forms.ModelChoiceField(
        label=_('Assistant'), queryset=None, to_field_name='uuid', empty_label=_('Select an assistant'))
    role = forms.ChoiceField(label=_('Role'), choices=RoleChoices, initial=RoleChoices.EDITOR)

    def __init__(self, *args, user, scope, **kwargs):
        # The sharing dialog has other forms with a role.
        super().__init__(*args, auto_id='id_assistant_%s', **kwargs)
        self.fields['assistant'].queryset = get_shareable_assistants(user, scope).exclude(
            user__in=RoleAssignment.objects.filter(**get_scope_filter(scope)).values('user'))
        self.has_assistants = self.fields['assistant'].queryset.exists()

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get('assistant'):
            cleaned_data['user'] = cleaned_data['assistant'].user
        return cleaned_data
