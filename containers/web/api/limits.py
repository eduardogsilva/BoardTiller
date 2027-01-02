"""Limits of requests per minute, for each assistant and for each address that sends invalid keys."""

import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils.timezone import now

from accounts.attempts import get_network
from api.models import ApiUsage
from assistants.models import Assistant
from integrations.models import Integration

logger = logging.getLogger(__name__)

READING_METHODS = ('GET', 'HEAD', 'OPTIONS')


class LimitError(Exception):
    def __init__(self, seconds):
        self.seconds = seconds
        super().__init__(f'Request limit reached. Try again in {seconds} seconds.')


@transaction.atomic
def count_request(source, minute, limit, changes_limit=0, is_change=False):
    """Returns whether the request is allowed, and whether it is the first one refused in this minute."""
    usage, is_new = ApiUsage.objects.select_for_update().get_or_create(source=source, minute=minute)
    if is_new:
        ApiUsage.objects.filter(minute__lt=minute - timedelta(hours=1)).delete()
    if (limit and usage.requests >= limit) or (is_change and changes_limit and usage.changes >= changes_limit):
        is_first = not usage.was_refused
        usage.was_refused = True
        usage.save()
        return False, is_first
    usage.requests += 1
    usage.changes += is_change
    usage.save()
    return True, False


def get_current_minute():
    """The start of the minute and the seconds until the next one."""
    current = now()
    return current.replace(second=0, microsecond=0), 60 - current.second


def check_assistant(assistant, method):
    """Counts by assistant, so more keys do not increase the limit."""
    check_member(Assistant, assistant, method)


def check_integration(integration, method):
    check_member(Integration, integration, method)


def check_member(model, member, method):
    kind = model._meta.model_name
    minute, seconds = get_current_minute()
    is_allowed, is_first = count_request(
        f'{kind}:{member.uuid}', minute, settings.API_REQUESTS_PER_MINUTE, settings.API_CHANGES_PER_MINUTE,
        method not in READING_METHODS)
    if is_allowed:
        return
    if is_first:
        logger.warning('The %s %s reached the request limit.', kind, member.uuid)
        model.objects.filter(uuid=member.uuid).update(limited_at=now(), updated=now())
    raise LimitError(seconds)


def check_address(kind, address):
    """The same limit for each kind of request without a valid key."""
    minute, seconds = get_current_minute()
    network = get_network(address)
    is_allowed, is_first = count_request(f'{kind}:{network}', minute, settings.API_INVALID_KEYS_PER_MINUTE)
    if is_allowed:
        return
    if is_first:
        logger.warning('Too many requests of the kind %s from %s.', kind, network)
    raise LimitError(seconds)


def check_invalid_key(address):
    """Valid keys from the same address keep working, because AIs in the cloud share addresses."""
    check_address('address', address)


def check_registration(address):
    check_address('register', address)
