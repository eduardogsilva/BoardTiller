"""Identification of the applications that connect: metadata documents they publish, or registration in this server."""

import http.client
import ipaddress
import json
import secrets
import socket
import ssl
from datetime import timedelta
from urllib.parse import urlsplit

from django.utils import timezone

from mcp.models import Client

MAX_DOCUMENT_SIZE = 64 * 1024
FETCH_TIMEOUT = 5
DOCUMENT_LIFETIME = timedelta(hours=24)
MAX_REDIRECT_URIS = 20
LOOPBACK_HOSTS = ('localhost', '127.0.0.1', '::1')
# Addresses with these schemes run or open content in the browser instead of returning to an application.
UNSAFE_SCHEMES = ('javascript', 'data', 'vbscript', 'file', 'blob', 'about', 'ftp', 'ws', 'wss', 'view-source')


class ClientError(Exception):
    """The application cannot be identified, or what it sent is invalid."""


def is_public(address):
    address = ipaddress.ip_address(address)
    return address.is_global and not address.is_multicast


class PublicHTTPSConnection(http.client.HTTPSConnection):
    """Connects only to public addresses, so a document address cannot reach the internal network."""

    def connect(self):
        addresses = [item[4][0] for item in socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)]
        if not addresses or not all(map(is_public, addresses)):
            raise ClientError('The address of the application is not public.')
        # Connects to the address that was checked: resolving the name again could return another one.
        plain_socket = socket.create_connection((addresses[0], self.port), self.timeout)
        self.sock = self._context.wrap_socket(plain_socket, server_hostname=self.host)


def fetch_document(url):
    """Reads a metadata document. Redirects are not followed."""
    parts = urlsplit(url)
    connection = PublicHTTPSConnection(
        parts.hostname, timeout=FETCH_TIMEOUT, context=ssl.create_default_context())
    try:
        path = parts.path + (f'?{parts.query}' if parts.query else '')
        connection.request('GET', path, headers={'Accept': 'application/json', 'User-Agent': 'BoardTiller'})
        response = connection.getresponse()
        if response.status != 200:
            raise ClientError('The application information is not available.')
        content = response.read(MAX_DOCUMENT_SIZE + 1)
    except (OSError, http.client.HTTPException, UnicodeError) as error:
        raise ClientError('The application information is not available.') from error
    finally:
        connection.close()
    if len(content) > MAX_DOCUMENT_SIZE:
        raise ClientError('The application information is too large.')
    try:
        return json.loads(content)
    except ValueError as error:
        raise ClientError('The application information is invalid.') from error


def is_valid_redirect_uri(uri):
    if not isinstance(uri, str) or len(uri) > 500 or not uri.isprintable() or ' ' in uri:
        return False
    try:
        parts = urlsplit(uri)
        host = parts.hostname
    except ValueError:
        return False
    if not parts.scheme or parts.fragment or parts.scheme in UNSAFE_SCHEMES:
        return False
    if parts.scheme == 'http':
        return host in LOOPBACK_HOSTS
    if parts.scheme == 'https':
        return bool(host)
    return True


def read_client_values(metadata):
    """The name and the return addresses declared by an application."""
    if not isinstance(metadata, dict):
        raise ClientError('The application information is invalid.')
    uris = metadata.get('redirect_uris')
    if not isinstance(uris, list) or not 0 < len(uris) <= MAX_REDIRECT_URIS or not all(map(is_valid_redirect_uri, uris)):
        raise ClientError('The application has an invalid return address.')
    name = metadata.get('client_name')
    name = ' '.join(name.split())[:100] if isinstance(name, str) else ''
    name = ''.join(character for character in name if character.isprintable())
    return {'name': name or urlsplit(uris[0]).hostname or 'MCP', 'redirect_uris': uris}


def is_document_address(client_id):
    try:
        parts = urlsplit(client_id)
        return (parts.scheme == 'https' and bool(parts.hostname) and parts.path not in ('', '/')
                and not parts.fragment and not parts.username and client_id.isascii() and client_id.isprintable()
                and ' ' not in client_id and parts.port in (None, 443))
    except ValueError:
        return False


def find_client(client_id):
    """The application for the identifier sent by it, reading its metadata document when needed."""
    client = Client.objects.filter(client_id=client_id).first()
    if client and (client.fetched_at is None or client.fetched_at > timezone.now() - DOCUMENT_LIFETIME):
        return client
    if len(client_id) > 500 or not is_document_address(client_id):
        raise ClientError('The application is not registered.')
    document = fetch_document(client_id)
    values = read_client_values(document)
    if document.get('client_id') != client_id:
        raise ClientError('The application information is invalid.')
    return Client.objects.update_or_create(
        client_id=client_id, defaults={**values, 'fetched_at': timezone.now()})[0]


def register_client(metadata):
    """Registers an application that does not publish a metadata document."""
    values = read_client_values(metadata)
    # Registration is open, so the applications that never connected are not kept.
    Client.objects.filter(connections=None, updated__lt=timezone.now() - timedelta(days=1)).delete()
    return Client.objects.create(client_id=secrets.token_urlsafe(24), **values)


def accepts_redirect_uri(client, uri):
    """Programs installed on a computer may use any port of their own machine."""
    if uri in client.redirect_uris:
        return True
    if not is_valid_redirect_uri(uri):
        return False
    parts = urlsplit(uri)
    if parts.scheme != 'http':
        return False
    return any(
        (known.scheme, known.hostname, known.path, known.query) == ('http', parts.hostname, parts.path, parts.query)
        for known in map(urlsplit, client.redirect_uris))
