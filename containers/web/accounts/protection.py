"""What a form available without signing in requires before it is processed."""

from django.utils.translation import gettext as _

from accounts.challenge import challenge_is_solved


def check_form(request, scope):
    """Returns the reason to refuse a submitted form, which the page also displays. Call it once for each request."""
    if request.method != 'POST':
        return ''
    if not challenge_is_solved(request, scope):
        request.form_refusal = _('Browser verification failed. Try again.')
    return getattr(request, 'form_refusal', '')


def get_refused_values(request):
    """What was typed, except passwords, to fill in the form again without processing it."""
    return {name: request.POST[name] for name in ('username', 'email') if name in request.POST}
