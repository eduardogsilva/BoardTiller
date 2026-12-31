from crispy_forms.layout import Column, Layout, Row
from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm, BaseUserCreationForm, PasswordChangeForm, SetPasswordForm
from django.utils.translation import gettext_lazy as _

from core.forms import HelperMixin

User = get_user_model()


class SignUpForm(HelperMixin, BaseUserCreationForm):
    class Meta:
        model = User
        fields = ['username', 'email']
        help_texts = {'username': _('Letters, numbers and @ . + - _ only. Others use it to share boards with you.')}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['email'].required = True
        self.fields['password1'].help_text = _('At least 8 characters. Avoid common passwords.')
        self.fields['password2'].help_text = ''
        self.fields['username'].widget.attrs['autocapitalize'] = 'none'

    def clean(self):
        """Usernames are lowercase, so two accounts never differ only by case."""
        cleaned_data = super().clean()
        username = cleaned_data.get('username', '').lower()
        cleaned_data['username'] = username
        if username and User.objects.filter(username=username).exists():
            self.add_error('username', _('This username is not available.'))
        return cleaned_data


class InvitedSignUpForm(SignUpForm):
    def __init__(self, *args, address, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial['email'] = address
        self.fields['email'].disabled = True


class AddressForm(HelperMixin, forms.Form):
    email = forms.EmailField(label=_('Email address'), widget=forms.EmailInput(attrs={'autocomplete': 'email'}))


class SignInCodeForm(HelperMixin, forms.Form):
    code = forms.CharField(label=_('Code'), max_length=20, widget=forms.TextInput(attrs={
        'autocomplete': 'one-time-code', 'inputmode': 'numeric', 'autofocus': True}))

    def clean_code(self):
        return ''.join(self.cleaned_data['code'].split())


class SignInForm(HelperMixin, AuthenticationForm):
    def clean(self):
        if self.cleaned_data.get('username'):
            self.cleaned_data['username'] = self.cleaned_data['username'].lower()
        return super().clean()

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if user.is_assistant:
            raise self.get_invalid_login_error()


class ChangePasswordForm(HelperMixin, PasswordChangeForm):
    pass


class ResetPasswordForm(HelperMixin, SetPasswordForm):
    pass


class ChangeEmailForm(HelperMixin, forms.Form):
    email = forms.EmailField(label=_('New email address'), widget=forms.EmailInput(attrs={'autocomplete': 'email'}))
    password = forms.CharField(
        label=_('Current password'), strip=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'}))

    def __init__(self, user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get('email', '').lower() == self.user.email.lower():
            self.add_error('email', _('This is already your email address.'))
        if cleaned_data.get('password') and not self.user.check_password(cleaned_data['password']):
            self.add_error('password', _('Incorrect password.'))
        return cleaned_data


class PreferencesForm(HelperMixin, forms.ModelForm):
    class Meta:
        model = User
        fields = ['name', 'color', 'language', 'theme', 'timezone']
        help_texts = {'name': _('Displayed to other people instead of your username.')}
        labels = {'color': _('Avatar color')}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        automatic = [('', _('Automatic'))]
        self.fields['language'].choices = automatic + list(User._meta.get_field('language').flatchoices)
        self.fields['theme'].choices = automatic + list(User.Theme.choices)
        self.fields['timezone'].choices = [('', _('Default'))] + list(User._meta.get_field('timezone').flatchoices)
        self.helper.layout = Layout(
            Row(Column('name', css_class='col-md-6'), Column('color', css_class='col-md-6')),
            Row(Column('language', css_class='col-md-6'), Column('theme', css_class='col-md-6')),
            Row(Column('timezone', css_class='col-md-6')),
        )
