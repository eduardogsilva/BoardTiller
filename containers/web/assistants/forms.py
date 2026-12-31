from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from assistants.models import ApiKey
from core.colors import COLOR_CHOICES, DEFAULT_COLOR
from core.forms import DateInput, HelperMixin


class AssistantForm(HelperMixin, forms.Form):
    name = forms.CharField(label=_('Name'), max_length=80, help_text=_('Displayed on cards, comments and history.'))
    description = forms.CharField(
        label=_('Description'), max_length=200, required=False,
        help_text=_('Optional. Example: Personal assistant.'))
    color = forms.ChoiceField(label=_('Avatar color'), choices=COLOR_CHOICES, initial=DEFAULT_COLOR)


class ApiKeyForm(HelperMixin, forms.ModelForm):
    class Meta:
        model = ApiKey
        fields = ['name', 'expires_at']
        widgets = {'expires_at': DateInput()}
        help_texts = {'expires_at': _('Optional. The key is valid through this date.')}

    def clean(self):
        cleaned_data = super().clean()
        expires_at = cleaned_data.get('expires_at')
        if expires_at and expires_at < timezone.localdate():
            self.add_error('expires_at', _('Select today or a later date.'))
        return cleaned_data
