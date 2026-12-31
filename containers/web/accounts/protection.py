"""What a form available without signing in requires before it is processed."""

import logging

from django.utils.translation import gettext as _

from accounts.attempts import register_attempt
from accounts.challenge import challenge_is_solved
from core.actor import get_client_ip

logger = logging.getLogger(__name__)


def check_attempts(request):
    """Returns the reason to refuse a submitted form, which the page also displays."""
    request.sign_in_attempt = register_attempt(get_client_ip(request))
    if request.sign_in_attempt:
        return ''
    logger.warning('Too many attempts from %s in %s.', get_client_ip(request), request.resolver_match.url_name)
    request.form_refusal = _('Too many attempts. Try again later.')
    return request.form_refusal


def check_form(request, scope):
    """Checks the limit of attempts and the browser verification. Call it once for each request."""
    if request.method != 'POST':
        return ''
    if not check_attempts(request) and not challenge_is_solved(request, scope):
        request.form_refusal = _('Browser verification failed. Try again.')
    return getattr(request, 'form_refusal', '')


def get_status(request):
    return 429 if getattr(request, 'sign_in_attempt', True) is None else 200


def get_refused_values(request):
    """What was typed, except passwords, to fill in the form again without processing it."""
    return {name: request.POST[name] for name in ('username', 'email') if name in request.POST}
