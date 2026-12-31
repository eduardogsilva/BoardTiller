"""Limit of attempts for each IP address, shared by the forms available without signing in."""

from datetime import timedelta
from ipaddress import ip_address, ip_network

from django.conf import settings
from django.utils import timezone

from accounts.models import SignInAttempt

IPV6_PREFIX = 64


def get_network(address):
    """One connection usually has a whole /64 network of IPv6 addresses, so they count as one."""
    found = ip_address(address)
    if found.version == 6 and found.ipv4_mapped:
        found = found.ipv4_mapped
    return str(ip_network((found, IPV6_PREFIX), strict=False).network_address) if found.version == 6 else str(found)


def register_attempt(address):
    """Counts an attempt and returns it, or None if it is over the limits. Refused attempts do not count.

    It is counted before the limits are checked, so simultaneous attempts cannot exceed them.
    """
    now = timezone.now()
    network = get_network(address)
    SignInAttempt.objects.filter(created__lt=now - timedelta(hours=1)).delete()
    attempt = SignInAttempt.objects.create(network=network)
    attempts = SignInAttempt.objects.filter(network=network)
    per_minute, per_hour = settings.SIGN_IN_ATTEMPTS_PER_MINUTE, settings.SIGN_IN_ATTEMPTS_PER_HOUR
    is_over_minute = per_minute and attempts.filter(created__gt=now - timedelta(minutes=1)).count() > per_minute
    if is_over_minute or (per_hour and attempts.filter(succeeded=False).count() > per_hour):
        attempt.delete()
        return None
    return attempt


def mark_succeeded(request):
    """The hour does not count successful sign-ins."""
    attempt = getattr(request, 'sign_in_attempt', None)
    if attempt:
        attempt.succeeded = True
        attempt.save()
