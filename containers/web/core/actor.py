from dataclasses import dataclass

from django.conf import settings

ORIGIN_INTERFACE = 'interface'
ORIGIN_API = 'api'
ORIGIN_AUTOMATIC = 'automatic'
ORIGIN_COMMAND = 'command'


def get_client_ip(request):
    """The address of the client, read from the trusted proxies only."""
    proxies = settings.TRUSTED_PROXY_COUNT
    forwarded = [address.strip() for address in request.headers.get('X-Forwarded-For', '').split(',') if address.strip()]
    if proxies and len(forwarded) >= proxies:
        return forwarded[-proxies]
    return request.META.get('REMOTE_ADDR', '')


@dataclass(frozen=True)
class Actor:
    """Who performs an action and through which channel. Every service function receives one."""

    # Empty for automations, which have their own name and permissions.
    user: object
    origin: str = ORIGIN_INTERFACE
    api_key_name: str = ''
    ip_address: str = ''
    automation: object = None
    # Who made the change that started the automation.
    starter: object = None
    # What a request of an integration does, in the codes of its permissions.
    integration_action: str = ''

    @property
    def name(self):
        return f'Automation: {self.automation}' if self.automation else str(self.user)

    @property
    def is_assistant(self):
        return bool(self.user and self.user.is_assistant)

    @classmethod
    def from_request(cls, request):
        return cls(user=request.user, ip_address=get_client_ip(request))
