from ninja.security import HttpBearer

from api.limits import check_assistant, check_invalid_key
from assistants.services import authenticate_key
from core.actor import ORIGIN_API, Actor, get_client_ip


class ApiKeyAuth(HttpBearer):
    """Authenticates the assistant that owns the API key."""

    def authenticate(self, request, token):
        api_key = authenticate_key(token)
        if api_key is None:
            check_invalid_key(get_client_ip(request))
            return None
        check_assistant(api_key.assistant, request.method)
        request.user = api_key.assistant.user
        request.actor = Actor(
            user=request.user, origin=ORIGIN_API, api_key_name=api_key.name, ip_address=get_client_ip(request))
        return api_key
