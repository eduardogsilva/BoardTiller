"""Messages about the accounts. They are sent outside the request, so a slow server does not hold the page."""

import logging
from datetime import timedelta
from smtplib import SMTPResponseException
from threading import Thread

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone, translation
from django.utils.crypto import salted_hmac
from django.utils.translation import gettext as _

from accounts.models import EmailRequest

logger = logging.getLogger(__name__)

ADDRESS_LIMIT_PER_MINUTE = 1
ADDRESS_LIMIT_PER_HOUR = 5
IP_LIMIT_PER_HOUR = 20


def hash_address(address):
    return salted_hmac('accounts.emails', address.lower(), algorithm='sha256').hexdigest()


def allow_request(address, ip_address):
    """Counts a requested message and returns whether it is within the limits.

    Unknown addresses also count, so the answer does not reveal which ones have an account.
    """
    now = timezone.now()
    EmailRequest.objects.filter(created__lt=now - timedelta(days=1)).delete()
    address_hash = hash_address(address)
    last_hour = EmailRequest.objects.filter(created__gt=now - timedelta(hours=1))
    from_address = last_hour.filter(address_hash=address_hash)
    if (from_address.filter(created__gt=now - timedelta(minutes=1)).count() >= ADDRESS_LIMIT_PER_MINUTE
            or from_address.count() >= ADDRESS_LIMIT_PER_HOUR
            or (ip_address and last_hour.filter(ip_address=ip_address).count() >= IP_LIMIT_PER_HOUR)):
        return False
    EmailRequest.objects.create(address_hash=address_hash, ip_address=ip_address or None)
    return True


def deliver(message, kind):
    """Returns whether it was sent. The log never includes the address or the content of the message."""
    try:
        message.send()
        return True
    except Exception as error:
        code = f' {error.smtp_code}' if isinstance(error, SMTPResponseException) else ''
        logger.error('The %s email was not sent: %s%s', kind, type(error).__name__, code)
        return False


def build_message(user, address, subject, paragraphs, button='', url='', code='', sections=(), footer=None):
    context = {
        'app_name': settings.APP_NAME, 'subject': subject,
        'greeting': _('Hello, %(name)s.') % {'name': user} if user else _('Hello.'),
        'paragraphs': paragraphs, 'button': button, 'url': url, 'code': code, 'sections': sections, 'footer': footer,
        'language': translation.get_language(),
    }
    message = EmailMultiAlternatives(subject, render_to_string('emails/message.txt', context), to=[address])
    message.attach_alternative(render_to_string('emails/message.html', context), 'text/html')
    return message


def send(kind, *args, **kwargs):
    message = build_message(*args, **kwargs)
    transaction.on_commit(lambda: Thread(target=deliver, args=(message, kind)).start())


def use_language_of(user):
    return translation.override(user.language or translation.get_language())


def send_verification(user, address, url):
    with use_language_of(user):
        send('verification', user, address, _('Verify your email address'), [
            _('Use the button below to verify the email address of your account. The link is valid for 24 hours.'),
            _('If you did not request this message, ignore it.'),
        ], _('Verify email'), url)


def send_existing_account(user, url):
    with use_language_of(user):
        send('existing account', user, user.email, _('You already have a BoardTiller account'), [
            _('Someone tried to use this email address in another account, but it already belongs to yours. '
              'Your username is %(username)s.') % {'username': user.username},
            _('If this was not you, no action is needed.'),
        ], _('Sign in'), url)


def send_recovery(user, url):
    with use_language_of(user):
        send('recovery', user, user.email, _('Reset your password'), [
            _('Use the button below to choose a new password for %(username)s. The link is valid for 1 hour and can be '
              'used once.') % {'username': user.username},
            _('If you did not request this message, ignore it. Your password will not change.'),
        ], _('Reset password'), url)


def send_invitation(invitation, invited_user, url):
    """In the language of the person who has the address, or else of the sender."""
    sender = invitation.invited_by
    with use_language_of(invited_user or sender):
        values = {
            'name': sender, 'username': sender.username, 'place': invitation.scope,
            'role': invitation.get_role_display(),
        }
        if invitation.scope is None:
            subject = _('%(name)s invited you to BoardTiller')
            text = _('%(name)s (@%(username)s) invited you to create a BoardTiller account.')
        else:
            subject = _('%(name)s invited you to "%(place)s" on BoardTiller')
            text = (
                _('%(name)s (@%(username)s) invited you to the board "%(place)s" with the %(role)s role.')
                if invitation.board else
                _('%(name)s (@%(username)s) invited you to the organization "%(place)s" with the %(role)s role.'))
        send('invitation', invited_user, invitation.email, subject % values, [
            text % values,
            _('The invitation is valid for 24 hours and can be used once.'),
            _('If you do not know this person, ignore this message.'),
        ], _('Accept invitation'), url)


def send_transfer(transfer, sender, url):
    with use_language_of(transfer.recipient):
        values = {'name': sender, 'username': sender.username, 'place': transfer.organization}
        send('transfer', transfer.recipient, transfer.recipient.email, _(
            '%(name)s wants to transfer "%(place)s" to you') % values, [
            _('%(name)s (@%(username)s) wants to transfer the organization "%(place)s" to your account. Accept the '
              'transfer to become its owner.') % values,
            _('The request is valid for 7 days.'),
            _('If you do not know this person, ignore this message.'),
        ], _('Review transfer'), url)


def send_sign_in_code(user, code):
    with use_language_of(user):
        send('sign-in code', user, user.email, _('Your sign-in code'), [
            _('Enter this code to sign in as %(username)s. It is valid for 10 minutes and can be used once.') % {
                'username': user.username},
            _('If you did not try to sign in, someone else knows your password. Change it immediately.'),
        ], code=code)


def send_password_notice(user):
    if settings.EMAILS_ENABLED and user.email_verified_at:
        with use_language_of(user):
            send('password notice', user, user.email, _('Your password was changed'), [
                _('The password of your account, %(username)s, was changed.') % {'username': user.username},
                _('If this was not you, reset your password immediately from the sign-in page.'),
            ])


def send_address_notice(user, previous_address):
    with use_language_of(user):
        send('address notice', user, previous_address, _('Your email address was changed'), [
            _('The email address of your account, %(username)s, was changed. This address no longer receives its '
              'messages.') % {'username': user.username},
            _('If this was not you, contact the administrator of this installation.'),
        ])
