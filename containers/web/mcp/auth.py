"""Who is calling the MCP server: an application connected by its owner, or a program with an API key."""

from api.limits import check_invalid_key
from assistants.services import KEY_PREFIX, authenticate_key
from core.actor import ORIGIN_API, Actor, get_client_ip
from mcp.services import find_connection, use_connection


def authenticate(request):
    """Sets the assistant as the user of the request and returns whether the credential is valid."""
    scheme, separator, token = request.headers.get('Authorization', '').partition(' ')
    token = token.strip()
    if scheme.lower() != 'bearer' or not token:
        return False
    address = get_client_ip(request)
    if token.startswith(KEY_PREFIX):
        credential = authenticate_key(token)
    else:
        credential = find_connection(token)
        if credential and not use_connection(credential):
            # Expected every hour, before the application renews its access. Not an attempt to guess.
            return False
    if credential is None:
        check_invalid_key(address)
        return False
    request.auth = credential
    request.user = credential.assistant.user
    request.actor = Actor(
        user=request.user, origin=ORIGIN_API, api_key_name=credential.name, ip_address=address)
    return True
