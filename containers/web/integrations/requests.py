"""The log of the requests of each integration."""

from datetime import timedelta

from django.utils import timezone

from core.actor import get_client_ip
from integrations.models import Integration, IntegrationRequest, WebhookDelivery
from integrations.notices import Notice, send_notice

DAYS_KEPT = 30
MAX_KEPT = 10_000
REFUSED_LIMIT = 20
REFUSED_PERIOD = timedelta(hours=1)


def log_request(integration, request, status):
    if not Integration.objects.filter(uuid=integration.uuid).exists():
        return
    saved = IntegrationRequest.objects.create(
        tenant=integration.tenant, integration=integration, method=request.method, path=request.path[:300],
        status=status, ip_address=get_client_ip(request) or None)
    if saved.was_refused and get_refused(integration).filter(
            created__gt=timezone.now() - REFUSED_PERIOD).count() >= REFUSED_LIMIT:
        send_notice(integration, Notice.MANY_REFUSED)


def get_refused(integration):
    return integration.requests.filter(status__in=(401, 403, 404))


def delete_old_logs():
    """Called by the background process."""
    oldest = timezone.now() - timedelta(days=DAYS_KEPT)
    IntegrationRequest.objects.filter(created__lt=oldest).delete()
    WebhookDelivery.objects.filter(created__lt=oldest).delete()
    for integration in Integration.objects.all():
        first_extra = list(integration.requests.values_list('created', flat=True)[MAX_KEPT:MAX_KEPT + 1])
        if first_extra:
            integration.requests.filter(created__lte=first_extra[0]).delete()
