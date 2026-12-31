from django import forms
from django.utils.translation import gettext_lazy as _

from activity.models import ActivityEntry
from activity.sentences import ACTIONS, OBJECT_TYPES
from core.forms import DateInput


class ActivityFilterForm(forms.Form):
    q = forms.CharField(label=_('Search'), required=False, max_length=100)
    action = forms.ChoiceField(label=_('Action'), required=False)
    area = forms.ChoiceField(label=_('Area'), required=False)
    origin = forms.ChoiceField(label=_('Origin'), required=False)
    date_from = forms.DateField(label=_('From'), required=False, widget=DateInput())
    date_to = forms.DateField(label=_('To'), required=False, widget=DateInput())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        everything = [('', _('All'))]
        self.fields['action'].choices = everything + list(ACTIONS.items())
        self.fields['area'].choices = everything + list(OBJECT_TYPES.items())
        self.fields['origin'].choices = everything + list(ActivityEntry.Origin.choices)
