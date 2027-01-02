"""Sends events of the cards to the address of an integration, signed with its secret."""

import hashlib
import hmac
import http.client
import json
import logging
import ssl
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from functools import partial
from urllib.parse import urlsplit

from django.conf import settings
from django.db import connection, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_noop

from boards.models import Card
from integrations.catalog import WebhookEvent
from integrations.models import WebhookDelivery
from integrations.notices import Notice, send_notice
from mcp.clients import ClientError, PublicHTTPSConnection
from notifications.models import Kind

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT = 10
TEST_EVENT = 'test'
EVENTS = {
    Kind.ASSIGNED: WebhookEvent.ASSIGNED,
    Kind.MENTION: WebhookEvent.MENTIONED,
    Kind.COMMENT: WebhookEvent.COMMENTED,
    Kind.CHANGE: WebhookEvent.CHANGED,
}
# The time until each new attempt. The first one happens right after the change.
RETRY_DELAYS = [
    timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2), timedelta(hours=12)]
# While an attempt is in progress, the background process does not repeat it.
ATTEMPT_LEASE = timedelta(minutes=1)
MAX_SENT_AT_ONCE = 50

executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix='webhook')


def can_receive(integration, card):
    return integration.is_active and Card.objects.accessible_by(integration.user).filter(uuid=card.uuid).exists()


def queue_event(integration, kind, card, entry):
    """Called in the transaction of the change. Cards that the integration cannot read are never mentioned."""
    event = EVENTS.get(kind)
    if not integration.webhook_url or event not in integration.webhook_events or not can_receive(integration, card):
        return
    text = next((change.get('after', '') for change in entry.changes if change['field'] == 'text'), '')
    content = {
        'board_uuid': str(card.scope_board.uuid),
        'card': {
            'uuid': str(card.uuid), 'title': card.title, 'column_uuid': str(card.column.uuid),
            'url': settings.SITE_URL + reverse('card_detail', args=[card.uuid])},
        'author_name': entry.user_name, 'action': entry.action, 'object_type': entry.object_type,
        'object_uuid': str(entry.object_uuid),
    }
    if entry.object_type == 'comment':
        content['comment'] = {'uuid': str(entry.object_uuid), 'text': text}
    return create_delivery(integration, event, content, card)


def create_delivery(integration, event, content, card=None):
    delivery = WebhookDelivery.objects.create(
        tenant=integration.tenant, integration=integration, event=event, card=card,
        content=content, next_attempt_at=timezone.now() + ATTEMPT_LEASE)
    transaction.on_commit(partial(executor.submit, send_in_background, delivery.uuid))
    return delivery


def send_test(integration):
    return create_delivery(integration, TEST_EVENT, {'board_uuid': str(integration.board.uuid)})


def sign(secret, timestamp, body):
    return 'sha256=' + hmac.new(secret.encode(), f'{timestamp}.'.encode() + body, hashlib.sha256).hexdigest()


def post(url, body, headers):
    """Returns the status of the answer. Redirects are not followed, and only public addresses are accepted."""
    parts = urlsplit(url)
    target = PublicHTTPSConnection(
        parts.hostname, parts.port or 443, timeout=REQUEST_TIMEOUT, context=ssl.create_default_context())
    try:
        target.request('POST', (parts.path or '/') + (f'?{parts.query}' if parts.query else ''), body, headers)
        return target.getresponse().status
    finally:
        target.close()


def attempt(delivery):
    """Sends a delivery once and saves the result. The access is checked again, because it may have changed."""
    integration = delivery.integration
    status, error = None, ''
    is_final = not integration.webhook_url or (
        not can_receive(integration, delivery.card) if delivery.card else not integration.is_active)
    if is_final:
        error = gettext_noop('Canceled: the webhook or the access was removed.')
    else:
        body = json.dumps({
            'event': delivery.event, 'delivery': str(delivery.uuid), 'created': delivery.created.isoformat(),
            **delivery.content}, ensure_ascii=False).encode()
        timestamp = str(int(timezone.now().timestamp()))
        try:
            status = post(integration.webhook_url, body, {
                'Content-Type': 'application/json', 'User-Agent': 'BoardTiller',
                'X-BoardTiller-Event': delivery.event, 'X-BoardTiller-Delivery': str(delivery.uuid),
                'X-BoardTiller-Timestamp': timestamp,
                'X-BoardTiller-Signature': sign(integration.webhook_secret, timestamp, body)})
        except ClientError:
            error = gettext_noop('The address is not public.')
        except TimeoutError:
            error = gettext_noop('The connection timed out.')
        except ssl.SSLError:
            error = gettext_noop('The TLS certificate is invalid.')
        except (OSError, ValueError, http.client.HTTPException):
            error = gettext_noop('The connection failed.')
    delivery.attempts += 1
    delivery.response_status, delivery.error = status, error
    if status is not None and 200 <= status < 300:
        delivery.status, delivery.next_attempt_at = delivery.Status.DELIVERED, None
    elif is_final or delivery.event == TEST_EVENT or delivery.attempts > len(RETRY_DELAYS):
        delivery.status, delivery.next_attempt_at = delivery.Status.FAILED, None
    else:
        delivery.next_attempt_at = timezone.now() + RETRY_DELAYS[delivery.attempts - 1]
    delivery.save()
    if delivery.status == delivery.Status.FAILED and not is_final and delivery.event != TEST_EVENT:
        send_notice(integration, Notice.WEBHOOK_FAILED)


def get_pending():
    return WebhookDelivery.objects.filter(status=WebhookDelivery.Status.PENDING).select_related(
        'integration__user', 'integration__board', 'card__column')


def send_in_background(uuid):
    try:
        delivery = get_pending().filter(uuid=uuid, attempts=0).first()
        if delivery:
            attempt(delivery)
    except Exception:
        logger.exception('The webhook delivery failed.')
    finally:
        connection.close()


def send_pending():
    """Called by the background process, for the new attempts and for what was interrupted."""
    now = timezone.now()
    for delivery in get_pending().filter(next_attempt_at__lte=now).order_by('next_attempt_at')[:MAX_SENT_AT_ONCE]:
        # Another process may have taken it in the meantime.
        if WebhookDelivery.objects.filter(
                uuid=delivery.uuid, next_attempt_at=delivery.next_attempt_at).update(
                next_attempt_at=now + ATTEMPT_LEASE, updated=now):
            attempt(delivery)
