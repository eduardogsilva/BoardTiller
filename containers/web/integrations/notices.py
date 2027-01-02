"""Warnings about an integration, for those who manage it. Each one is sent at most once a day."""

from datetime import timedelta

from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from core.permissions import INTEGRATIONS_MANAGE
from integrations.models import Integration
from notifications.models import Kind, Notification
from notifications.services import notify_integration
from tenancy.access import user_can
from tenancy.services import get_board_users

EXPIRING_DAYS = 7
NOTICE_INTERVAL = timedelta(days=1)


class Notice(models.TextChoices):
    EXPIRING = 'expiring', _('The key of "%(name)s" expires on %(date)s.')
    EXPIRED = 'expired', _('The key of "%(name)s" has expired.')
    NEW_ADDRESS = 'new_address', _('The key of "%(name)s" was used from a new IP address.')
    MANY_REFUSED = 'many_refused', _('Many requests of "%(name)s" were refused in the last hour.')
    WEBHOOK_FAILED = 'webhook_failed', _('A webhook delivery of "%(name)s" failed after all attempts.')


def get_managers(board):
    return [user for user in get_board_users(board) if user.is_person and user_can(user, INTEGRATIONS_MANAGE, board)]


def send_notice(integration, notice, since=None):
    """The period without another one begins at the given date, or one day ago."""
    since = since or timezone.now() - NOTICE_INTERVAL
    if Notification.objects.filter(
            integration=integration, kind=Kind.INTEGRATION, message=notice, created__gt=since).exists():
        return
    notify_integration(get_managers(integration.board), integration, notice)


def notify_expiring_keys():
    """Called by the background process. Once before the key expires and once after it, for each expiration date."""
    today = timezone.localdate()
    for integration in Integration.objects.filter(
            revoked_at=None, expires_at__range=(today - timedelta(days=1), today + timedelta(days=EXPIRING_DAYS)),
    ).select_related('user', 'board'):
        notice = Notice.EXPIRED if integration.is_expired else Notice.EXPIRING
        send_notice(integration, notice, since=timezone.now() - timedelta(days=EXPIRING_DAYS + 1))
