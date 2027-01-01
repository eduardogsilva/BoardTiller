from crispy_forms.helper import FormHelper
from django import forms
from django.template.loader import render_to_string


class HelperMixin:
    """Leaves the form tag, the CSRF token and the buttons to the template."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = FormHelper(self)
        self.helper.form_tag = False
        self.helper.disable_csrf = True


class DateInput(forms.DateInput):
    input_type = 'date'

    def __init__(self, **kwargs):
        super().__init__(format='%Y-%m-%d', **kwargs)


class ColorInput(forms.Select):
    """One sample for each color."""

    def render(self, name, value, attrs=None, renderer=None):
        return render_to_string('includes/color_input.html', {
            'name': name, 'selected': value, 'choices': [choice for choice in self.choices if choice[0]],
            'id': (attrs or {}).get('id', '')})


def add_validation_errors(form, error):
    """Shows errors raised by a service function next to the fields they mention."""
    if hasattr(error, 'error_dict'):
        for name, errors in error.error_dict.items():
            form.add_error(name if name in form.fields else None, errors)
    else:
        form.add_error(None, error)
