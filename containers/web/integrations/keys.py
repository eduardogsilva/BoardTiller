"""Authenticates the requests of integrations and checks whether their permissions include them."""

from ipaddress import ip_address, ip_network

from django.core.exceptions import PermissionDenied
from django.utils import timezone

from accounts.attempts import get_network
from api.limits import check_integration, check_invalid_key
from assistants.services import hash_key
from core.actor import ORIGIN_API, Actor, get_client_ip
from integrations.catalog import ROUTES
from integrations.models import Integration
from integrations.notices import Notice, send_notice

API_ROUTE = 'api/v1/'
MAX_KNOWN_NETWORKS = 50


def is_allowed_address(integration, address):
    if not integration.allowed_addresses:
        return True
    try:
        found = ip_address(address)
    except ValueError:
        return False
    found = getattr(found, 'ipv4_mapped', None) or found
    return any(found in ip_network(allowed) for allowed in integration.allowed_addresses)


def register_use(integration, address):
    """Saves the use without changing the version of pages that display other data of the integration."""
    now = timezone.now()
    values = {'last_used_at': now, 'last_address': address or None, 'updated': now}
    network = get_network(address) if address else ''
    is_new = network and network not in integration.known_networks
    if is_new:
        values['known_networks'] = [*integration.known_networks, network][-MAX_KNOWN_NETWORKS:]
    Integration.objects.filter(uuid=integration.uuid).update(**values)
    # The first address is the expected one.
    if is_new and integration.known_networks:
        send_notice(integration, Notice.NEW_ADDRESS)


def authenticate_integration(request, full_key):
    """Returns the integration, or None for an invalid key. Refuses what its permissions do not include."""
    address = get_client_ip(request)
    integration = Integration.objects.filter(key_hash=hash_key(full_key)).select_related(
        'user', 'board', 'tenant').first()
    if integration is None:
        check_invalid_key(address)
        return None
    check_integration(integration, request.method)
    # From here on, the request is in the log of the integration.
    request.integration = integration
    if not integration.is_active:
        return None
    if not is_allowed_address(integration, address):
        raise PermissionDenied('This key does not accept requests from this address.')
    register_use(integration, address)
    user = integration.user
    # The access functions read the permissions from the user.
    user.integration = integration
    route = request.resolver_match.route.removeprefix(API_ROUTE).replace('<uuid>', '{uuid}')
    action = ROUTES.get((request.method, route))
    if action is None:
        raise PermissionDenied('This request is not available to integrations.')
    if not integration.allows(action):
        raise PermissionDenied('The permissions of this key do not include this request.')
    request.user = user
    request.actor = Actor(
        user=user, origin=ORIGIN_API, api_key_name=str(user), ip_address=address, integration_action=str(action))
    return integration
