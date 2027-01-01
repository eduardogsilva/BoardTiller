"""The email with the activity that the person has not read, sent in groups."""

from datetime import timedelta
from itertools import groupby
from zoneinfo import ZoneInfo

from django.conf import settings
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from accounts.emails import build_message, deliver, use_language_of
from accounts.models import User
from notifications.models import Kind, Notification
from notifications.sentences import describe_notification, get_excerpt
from notifications.services import get_settings

MAX_ITEMS = 50


def get_pending(user):
    """Unread, not sent yet, and of the types that the person receives by email."""
    return Notification.objects.accessible_by(user).filter(
        read_at=None, emailed_at=None, kind__in=get_settings(user).email,
    ).exclude(kind=Kind.DUE, card__completed=True)


def send_summaries():
    """Sends one message to each person whose oldest unread notification waited for the whole interval."""
    if not settings.EMAILS_ENABLED or not settings.NOTIFICATION_EMAIL_HOURS:
        return
    limit = timezone.now() - timedelta(hours=settings.NOTIFICATION_EMAIL_HOURS)
    waiting = Notification.objects.filter(read_at=None, emailed_at=None, created__lte=limit)
    for user in User.objects.filter(
            uuid__in=waiting.values('user__uuid'), is_active=True, email_verified_at__isnull=False):
        pending = get_pending(user)
        if get_settings(user).emails_enabled and pending.filter(created__lte=limit).exists():
            send_summary(user, pending)


def send_summary(user, pending):
    notifications = list(pending.select_related('card__column__board', 'entry').order_by(
        'card__column__board__name', 'card__column__board__uuid', '-updated'))
    with use_language_of(user), timezone.override(ZoneInfo(user.timezone or settings.TIME_ZONE)):
        sections = [{
            'title': board.name,
            'items_list': [{
                'text': describe_notification(item), 'detail': get_excerpt(item),
                'url': settings.SITE_URL + reverse('card_detail', args=[item.card.uuid]),
            } for item in items],
        } for board, items in groupby(notifications[:MAX_ITEMS], key=lambda item: item.card.column.board)]
        total = len(notifications)
        message = build_message(
            user, user.email,
            ngettext('%(count)d unread notification', '%(count)d unread notifications', total) % {'count': total},
            [_('This is the activity on your cards since the last summary.')], _('Open BoardTiller'),
            settings.SITE_URL + '/', sections=sections, footer={
                'text': _('Change or disable these emails'),
                'url': settings.SITE_URL + reverse('notification_settings')})
    # Read by the person or changed while the message was prepared: what was listed is what was sent.
    if deliver(message, 'notification summary'):
        Notification.objects.filter(uuid__in=[item.uuid for item in notifications]).update(emailed_at=timezone.now())
