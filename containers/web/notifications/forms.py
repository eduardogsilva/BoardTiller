from django import forms
from django.conf import settings
from django.utils.translation import gettext_lazy as _

from boards.models import Board
from notifications.models import Kind, MutedBoard

CHANNELS = {'bell': _('Bell'), 'browser': _('Devices'), 'email': _('Email')}


class NotificationSettingsForm(forms.Form):
    bell = forms.MultipleChoiceField(choices=Kind, required=False)
    browser = forms.MultipleChoiceField(choices=Kind, required=False)
    email = forms.MultipleChoiceField(choices=Kind, required=False)
    emails_enabled = forms.BooleanField(
        label=_('Enable activity emails'), required=False,
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}))
    muted_boards = forms.ModelMultipleChoiceField(
        Board.objects.none(), label=_('Muted boards'), to_field_name='uuid', required=False,
        widget=forms.CheckboxSelectMultiple)

    def __init__(self, user, saved, *args, **kwargs):
        super().__init__(*args, initial={
            'bell': saved.bell, 'browser': saved.browser, 'email': saved.email,
            'emails_enabled': saved.emails_enabled,
            'muted_boards': list(Board.objects.filter(
                uuid__in=MutedBoard.objects.filter(user=user).values('board__uuid')).values_list('uuid', flat=True)),
        }, **kwargs)
        self.fields['muted_boards'].queryset = Board.objects.accessible_by(user).order_by('name')
        if not (settings.EMAILS_ENABLED and settings.NOTIFICATION_EMAIL_HOURS):
            del self.fields['email'], self.fields['emails_enabled']

    def get_table(self):
        """One row for each type, with one checkbox for each channel."""
        channels = [name for name in CHANNELS if name in self.fields]
        return {
            'channels': [CHANNELS[name] for name in channels],
            'rows': [{
                'label': kind.label,
                'cells': [{
                    'name': name, 'value': kind.value, 'label': CHANNELS[name],
                    'is_checked': kind.value in (self[name].value() or []),
                } for name in channels],
            } for kind in Kind],
        }
