from django import forms
from django.utils.translation import gettext_lazy as _

from assistants.models import Assistant


class ConnectionForm(forms.Form):
    assistant = forms.ModelChoiceField(
        Assistant.objects.none(), label=_('Assistant'), to_field_name='uuid', empty_label=None,
        widget=forms.RadioSelect(attrs={'class': 'form-check-input m-0 flex-shrink-0'}))

    def __init__(self, assistants, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['assistant'].queryset = assistants
        if len(assistants) == 1:
            self.initial['assistant'] = assistants[0].uuid
