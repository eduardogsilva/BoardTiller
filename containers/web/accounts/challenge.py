"""Browser verification: a proof of work, in the format of Altcha, solved before a form is accepted."""

import base64
import hashlib
import json
import logging
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

from django.http import Http404, JsonResponse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from accounts.models import UsedChallenge

logger = logging.getLogger(__name__)

SCOPES = ('sign_in', 'sign_up', 'invitation', 'recovery')
MAX_NUMBER = 1_000_000
CHALLENGE_LIFETIME = timedelta(minutes=10)
# Created by the command disable_browser_verification. Docker empties this folder every time the container starts, so
# the verification is always enabled again after a restart.
DISABLED_FILE = Path('/dev/shm/boardtiller_browser_verification_disabled')


def sign(challenge):
    return salted_hmac('accounts.challenge', challenge, algorithm='sha256').hexdigest()


def create_challenge(scope):
    """The solution is only accepted by the forms of the same scope."""
    expires_at = int((timezone.now() + CHALLENGE_LIFETIME).timestamp())
    # The final separator keeps digits from moving between the salt and the number.
    salt = f'{secrets.token_hex(12)}.{expires_at}.{scope}.'
    challenge = hashlib.sha256(f'{salt}{secrets.randbelow(MAX_NUMBER)}'.encode()).hexdigest()
    return {
        'algorithm': 'SHA-256', 'challenge': challenge, 'maxnumber': MAX_NUMBER, 'salt': salt,
        'signature': sign(challenge),
    }


def challenge_is_disabled():
    return DISABLED_FILE.exists()


def use_solution(altcha, scope):
    """Accepts a solution once. Returns the reason to refuse it, which the page displays in the details."""
    if not altcha:
        return 'missing'
    try:
        solution = json.loads(base64.b64decode(altcha, validate=True))
        challenge, salt, number = str(solution['challenge']), str(solution['salt']), int(solution['number'])
        nonce, expires_at, challenge_scope, separator = salt.split('.')
        expires_at = int(expires_at)
        signature = str(solution['signature'])
    except (KeyError, OverflowError, RecursionError, TypeError, ValueError):
        return 'invalid'
    if not constant_time_compare(signature, sign(challenge)):
        return 'invalid'
    if hashlib.sha256(f'{salt}{number}'.encode()).hexdigest() != challenge:
        return 'invalid'
    if challenge_scope != scope or separator:
        return 'invalid'
    if expires_at < timezone.now().timestamp():
        return 'expired'
    UsedChallenge.objects.filter(expires_at__lt=timezone.now()).delete()
    expiration = datetime.fromtimestamp(expires_at, tz=UTC)
    if not UsedChallenge.objects.get_or_create(challenge=challenge, defaults={'expires_at': expiration})[1]:
        return 'used'
    return ''


def challenge_is_solved(request, scope):
    """Checks the solution sent by a form. The same solution cannot be checked again."""
    if challenge_is_disabled():
        return True
    refusal = use_solution(request.POST.get('altcha', ''), scope)
    if refusal:
        logger.warning(
            'Browser verification refused in the %s form: %s. If you are locked out, run in this container: '
            'python manage.py disable_browser_verification', scope, refusal)
    # Read by accounts/includes/login_challenge.html.
    request.login_challenge_refusal = refusal
    return not refusal


@require_GET
@never_cache
def login_challenge(request, scope):
    if scope not in SCOPES:
        raise Http404
    return JsonResponse(create_challenge(scope))
