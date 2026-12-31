from datetime import timedelta

from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.core import signing
from django.db import connection, transaction
from django.db.models import Exists, F, OuterRef
from django.urls import reverse
from django.utils import timezone

from accounts import emails
from accounts.models import User
from accounts.sessions import end_other_sessions
from activity.services import record_account, set_fields
from boards.models import Board

VERIFICATION_SALT = 'accounts.email-verification'
UNVERIFIED_ACCOUNT_DAYS = 7
# Any fixed number, used only for the lock of the first account.
FIRST_ACCOUNT_LOCK = 7261


def is_sign_up_open():
    """With invitations only, the first account of the installation is still created without one."""
    return settings.SIGN_UP_MODE == 'open' or not User.objects.filter(kind=User.Kind.PERSON).exists()


def lock_first_account():
    """Two people signing up at the same time cannot both create the first account. Call it in a transaction."""
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_advisory_xact_lock(%s)', [FIRST_ACCOUNT_LOCK])


def needs_verification(user):
    return settings.EMAILS_ENABLED and user.email_verified_at is None


def find_verified(address):
    return User.objects.filter(
        email__iexact=address, email_verified_at__isnull=False, kind=User.Kind.PERSON, is_active=True).first()


def request_verification(request, user, ip_address, address=''):
    """Sends the link for an address of the user, by default the current one. Returns False if over the limits.

    An address that belongs to another account receives a notice instead, and the page shows no difference.
    """
    address = address or user.email
    if not emails.allow_request(address, ip_address):
        return False
    owner = find_verified(address)
    if owner and owner != user:
        emails.send_existing_account(owner, request.build_absolute_uri(reverse('login')))
        return True
    token = signing.dumps({'user': str(user.uuid), 'address': emails.hash_address(address)}, salt=VERIFICATION_SALT)
    emails.send_verification(user, address, request.build_absolute_uri(reverse('verify_email', args=[token])))
    return True


def read_verification(token):
    """The user and the address of a link, or None twice if the link is not valid."""
    try:
        values = signing.loads(token, salt=VERIFICATION_SALT, max_age=settings.EMAIL_VERIFICATION_TIMEOUT)
    except signing.BadSignature:
        return None, None
    user = User.objects.filter(uuid=values['user'], is_active=True).first()
    for address in ([user.pending_email, user.email] if user else []):
        if address and emails.hash_address(address) == values['address']:
            owner = find_verified(address)
            return (user, address) if owner in (None, user) else (None, None)
    return None, None


@transaction.atomic
def verify_email(actor, user, address):
    user = User.objects.select_for_update().get(uuid=user.uuid)
    if address == user.pending_email:
        previous_address, was_verified = user.email, user.email_verified_at
        changes = set_fields(user, {'email': address})
        user.pending_email = ''
        user.email_verified_at = timezone.now()
        user.save()
        record_account(actor, 'updated', user, changes)
        if was_verified:
            emails.send_address_notice(user, previous_address)
    elif user.email_verified_at is None:
        user.email_verified_at = timezone.now()
        user.save()
        record_account(actor, 'email_verified', user)
    return user


def change_email(request, actor, user, address):
    """The new address replaces the current one after it is verified. Returns False if over the limits."""
    if settings.EMAILS_ENABLED:
        if not request_verification(request, user, actor.ip_address, address):
            return False
        user.pending_email = address
        user.save()
        return True
    with transaction.atomic():
        changes = set_fields(user, {'email': address})
        user.email_verified_at = None
        user.save()
        record_account(actor, 'updated', user, changes)
    return True


def request_recovery(request, address, ip_address):
    """Sends a recovery link if the address has an account. Returns False only if over the limits."""
    if not emails.allow_request(address, ip_address):
        return False
    user = find_verified(address) or User.objects.filter(
        email__iexact=address, kind=User.Kind.PERSON, is_active=True,
    ).order_by(F('last_login').desc(nulls_last=True)).first()
    if user:
        emails.send_recovery(user, request.build_absolute_uri(
            reverse('reset_password', args=[user.uuid, default_token_generator.make_token(user)])))
    return True


def read_recovery(user_uuid, token):
    user = User.objects.filter(uuid=user_uuid, kind=User.Kind.PERSON, is_active=True).first()
    return user if user and default_token_generator.check_token(user, token) else None


@transaction.atomic
def reset_password(actor, user, password):
    """Also verifies the address, because the link was sent to it. Every session of the person ends."""
    user.set_password(password)
    if user.email_verified_at is None and find_verified(user.email) is None:
        user.email_verified_at = timezone.now()
        record_account(actor, 'email_verified', user)
    user.save()
    end_other_sessions(user)
    record_account(actor, 'password_reset', user)
    emails.send_password_notice(user)


def delete_unverified_accounts():
    """Releases the usernames of people who never verified the address. These accounts were never used."""
    User.objects.filter(
        kind=User.Kind.PERSON, email_verified_at__isnull=True, last_login__isnull=True, is_staff=False,
        is_superuser=False, created__lt=timezone.now() - timedelta(days=UNVERIFIED_ACCOUNT_DAYS),
    ).exclude(Exists(Board.objects.filter(tenant__owner=OuterRef('pk')))).delete()
