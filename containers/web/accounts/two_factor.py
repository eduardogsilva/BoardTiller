"""Sign-in code sent by email after the correct password, if EMAIL_2FA_ENABLED is set."""

import secrets
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.translation import gettext_lazy as _

from accounts import emails
from accounts.models import SignInCode, User

SESSION_KEY = 'sign_in_code'
CODE_LIFETIME = timedelta(minutes=10)
MAX_INVALID_CODES = 5
CODES_PER_HOUR = 10
# How long the correct password is remembered while the person looks for the code.
PASSWORD_LIFETIME = timedelta(minutes=30)

INVALID = _('Invalid code.')
EXPIRED = _('Expired code. Request another one.')
TOO_MANY = _('Too many invalid codes. Sign in again.')


def hash_code(user, code):
    return salted_hmac('accounts.two_factor', f'{user.uuid}:{code}', algorithm='sha256').hexdigest()


@transaction.atomic
def send_code(user):
    """Replaces the previous code. Returns False if over the limit of one per minute and some per hour."""
    now = timezone.now()
    User.objects.select_for_update().get(uuid=user.uuid)
    SignInCode.objects.filter(created__lt=now - timedelta(hours=1)).delete()
    codes = SignInCode.objects.filter(user=user)
    if codes.filter(created__gt=now - timedelta(minutes=1)).exists() or codes.count() >= CODES_PER_HOUR:
        return False
    codes.update(is_active=False)
    code = f'{secrets.randbelow(1_000_000):06}'
    SignInCode.objects.create(user=user, code_hash=hash_code(user, code))
    emails.send_sign_in_code(user, code)
    return True


@transaction.atomic
def check_code(user, code):
    """Uses the code. Returns the reason to refuse it, or an empty text."""
    found = SignInCode.objects.select_for_update().filter(
        user=user, is_active=True, created__gt=timezone.now() - CODE_LIFETIME).first()
    if found is None:
        return EXPIRED
    if constant_time_compare(found.code_hash, hash_code(user, code)):
        found.is_active = False
        found.save()
        return ''
    found.failures += 1
    found.is_active = found.failures < MAX_INVALID_CODES
    found.save()
    return INVALID if found.is_active else TOO_MANY


def remember_password(request, user, next_url):
    """The session remembers that the password was correct, but the person is not signed in yet."""
    request.session[SESSION_KEY] = {
        'user': str(user.uuid), 'password': user.get_session_auth_hash(), 'next': next_url,
        'expires': (timezone.now() + PASSWORD_LIFETIME).timestamp(),
    }


def get_waiting_user(request):
    """Who entered the correct password in this browser, unless it expired or the password changed."""
    values = request.session.get(SESSION_KEY)
    if not values or values['expires'] < timezone.now().timestamp():
        return None
    user = User.objects.filter(uuid=values['user'], is_active=True).first()
    return user if user and constant_time_compare(user.get_session_auth_hash(), values['password']) else None


def mask_address(address):
    name, domain = address.rsplit('@', 1)
    return f'{name[:1]}***@{domain}'
