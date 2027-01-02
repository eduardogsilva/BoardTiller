"""Web Push: notifications that arrive with the application closed, through the push service of each browser."""

import base64
import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache, partial
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import http_ece
import requests
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat, load_pem_private_key
from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.utils import timezone
from django.utils.translation import get_language, override
from django.utils.translation import gettext as _
from py_vapid import Vapid02

from accounts.sessions import describe_browser
from notifications.models import Kind, Notification, PushDevice
from notifications.queries import get_bell, get_settings
from notifications.sentences import describe_notification, get_excerpt

logger = logging.getLogger(__name__)

# Only the services of the browsers, so that nobody can make the server access another address.
PUSH_HOSTS = ('fcm.googleapis.com',)
PUSH_DOMAINS = ('.push.apple.com', '.push.services.mozilla.com', '.notify.windows.com')
MAX_ENDPOINT_SIZE = 1000
MAX_DEVICES = 10
# How long the service keeps a message for a device that is offline.
MESSAGE_LIFETIME = 24 * 60 * 60
SIGNATURE_LIFETIME = 12 * 60 * 60
REQUEST_TIMEOUT = 10
# The services accept up to 4096 bytes, with the encryption.
MAX_TITLE_SIZE = 100
MAX_BODY_SIZE = 500

executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix='push')
signatures = {}


def encode(content):
    return base64.urlsafe_b64encode(content).rstrip(b'=').decode()


def decode(text):
    return base64.b64decode(text + '=' * (-len(text) % 4), altchars=b'-_', validate=True)


@lru_cache(maxsize=1)
def load_private_key():
    return load_pem_private_key(settings.PUSH_KEY_FILE.read_bytes(), password=None)


def get_public_key():
    """What a browser needs to enable the notifications. Empty while the server has no keys."""
    try:
        key = load_private_key()
    except (OSError, ValueError):
        return ''
    return encode(key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint))


def is_push_address(endpoint):
    try:
        parts = urlsplit(endpoint)
        host = parts.hostname or ''
        return (parts.scheme == 'https' and parts.port in (None, 443) and not parts.username
                and not parts.password and endpoint.isascii() and endpoint.isprintable() and ' ' not in endpoint
                and len(endpoint) <= MAX_ENDPOINT_SIZE and (host in PUSH_HOSTS or host.endswith(PUSH_DOMAINS)))
    except ValueError:
        return False


def are_valid_keys(public_key, auth_secret):
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), decode(public_key))
        return len(decode(auth_secret)) == 16
    except ValueError:
        return False


def register_device(request, endpoint, public_key, auth_secret, is_new):
    """Returns whether the device is enabled. One that was removed from the list needs the action of the person."""
    session_key = request.session.session_key
    values = {
        'user': request.user, 'session_id': session_key, 'public_key': public_key, 'auth_secret': auth_secret,
        'browser': describe_browser(request.headers.get('User-Agent', '')), 'language': get_language(),
        'removed_at': None,
    }
    if not is_new and PushDevice.objects.filter(
            user=request.user, session_id=session_key, removed_at__isnull=False).exists():
        return False
    try:
        with transaction.atomic():
            PushDevice.objects.filter(session_id=session_key).exclude(endpoint=endpoint).delete()
            PushDevice.objects.update_or_create(endpoint=endpoint, defaults=values)
            devices = PushDevice.objects.filter(user=request.user).order_by('-updated')
            newest = list(devices.values_list('uuid', flat=True)[:MAX_DEVICES])
            PushDevice.objects.filter(user=request.user).exclude(uuid__in=newest).delete()
    except IntegrityError:
        # Another tab of the same browser registered it at the same time.
        pass
    return True


def get_devices(user):
    return PushDevice.objects.filter(user=user, removed_at=None, session__expire_date__gt=timezone.now())


def get_signature(endpoint):
    """The same signature is used for some hours, as the services recommend."""
    parts = urlsplit(endpoint)
    audience = f'{parts.scheme}://{parts.netloc}'
    headers, renew_at = signatures.get(audience, (None, 0))
    if time.time() >= renew_at:
        contact = settings.SITE_URL if settings.SITE_URL.startswith('https://') else 'mailto:admin@example.com'
        expiration = int(time.time()) + SIGNATURE_LIFETIME
        headers = Vapid02(load_private_key()).sign({'aud': audience, 'sub': contact, 'exp': expiration})
        signatures[audience] = headers, expiration - SIGNATURE_LIFETIME // 2
    return headers


def deliver(device, message):
    """Returns whether the push service accepted the message. The address is private, so it is never logged."""
    if not is_push_address(device.endpoint):
        return False
    try:
        content = http_ece.encrypt(
            json.dumps(message, ensure_ascii=False).encode(), salt=os.urandom(16),
            private_key=ec.generate_private_key(ec.SECP256R1()), dh=decode(device.public_key),
            auth_secret=decode(device.auth_secret), version='aes128gcm')
        answer = requests.post(device.endpoint, data=content, headers={
            **get_signature(device.endpoint), 'Content-Encoding': 'aes128gcm',
            'Content-Type': 'application/octet-stream', 'TTL': str(MESSAGE_LIFETIME), 'Urgency': 'high',
        }, timeout=REQUEST_TIMEOUT, allow_redirects=False)
    except (OSError, ValueError, http_ece.ECEException) as error:
        logger.warning('Push notification not sent: %s', type(error).__name__)
        return False
    if answer.status_code in (404, 410):
        # Notifications were disabled in the browser, or the application was uninstalled.
        device.delete()
        return False
    if not 200 <= answer.status_code < 300:
        logger.warning('Push notification refused by %s: %s', urlsplit(device.endpoint).hostname, answer.status_code)
        return False
    # The order of the devices follows the update date, so it does not change here.
    PushDevice.objects.filter(uuid=device.uuid).update(delivered_at=timezone.now())
    return True


def build_message(title, body, path, tag, unread):
    """In the Declarative Web Push format, which Apple devices display without the service worker."""
    return {'web_push': 8030, 'notification': {
        'title': title[:MAX_TITLE_SIZE], 'body': body[:MAX_BODY_SIZE], 'navigate': settings.SITE_URL + path,
        'tag': tag, 'app_badge': str(unread),
    }}


def describe(notification):
    """The title and the text, the same ones for the open page and for the closed application."""
    return notification.board.name, '\n'.join(
        filter(None, [describe_notification(notification), get_excerpt(notification)]))


def send_notification(uuid):
    """Runs in a separate thread. The access is checked again, because it may have changed."""
    try:
        notification = Notification.objects.filter(uuid=uuid, read_at=None).select_related(
            'user', 'board', 'card', 'entry').first()
        if notification is None:
            return
        user = notification.user
        if (not user.is_active or notification.kind not in get_settings(user).browser
                or not Notification.objects.accessible_by(user).filter(uuid=uuid).exists()
                or notification.kind == Kind.DUE and notification.card.completed):
            return
        unread = get_bell(user).filter(read_at=None).count()
        for device in get_devices(user):
            with (override(user.language or device.language or settings.LANGUAGE_CODE),
                  timezone.override(ZoneInfo(user.timezone or settings.TIME_ZONE))):
                title, body = describe(notification)
            deliver(device, build_message(title, body, notification.get_absolute_url(), str(uuid), unread))
    except Exception:
        logger.exception('Push notification failed')
    finally:
        connection.close()


def schedule(notification):
    """Sends after the transaction is saved, without making anyone wait."""
    if PushDevice.objects.filter(user=notification.user, removed_at=None).exists():
        transaction.on_commit(partial(executor.submit, send_notification, notification.uuid))


def send_test(user, session_key):
    """Sends to the device of this session. Returns whether it was accepted."""
    device = get_devices(user).filter(session_id=session_key).first()
    return bool(device) and deliver(device, build_message(
        settings.APP_NAME, _('Notifications enabled on this device.'), '/notifications/', 'test',
        get_bell(user).filter(read_at=None).count()))
