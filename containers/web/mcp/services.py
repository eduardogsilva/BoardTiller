"""Connections of applications, with the authorization code flow of OAuth 2.1 and PKCE."""

import base64
import secrets
from datetime import timedelta
from hashlib import sha256
from hmac import compare_digest

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from activity.services import record
from assistants.services import hash_key
from core.permissions import ASSISTANTS_MANAGE
from mcp.models import Connection
from tenancy.access import require_permission

ACCESS_PREFIX = 'bta_'
REFRESH_PREFIX = 'btr_'
CODE_LIFETIME = timedelta(minutes=1)
ACCESS_LIFETIME = timedelta(hours=1)
# An application that did not receive the answer may repeat the renewal during this time.
REFRESH_TOLERANCE = timedelta(minutes=1)


class GrantError(Exception):
    """The code or the token cannot be exchanged."""


@transaction.atomic
def authorize_connection(actor, client, assistant, redirect_uri, code_challenge):
    """Returns the single-use code that the application exchanges for its tokens."""
    require_permission(actor.user, ASSISTANTS_MANAGE, assistant)
    Connection.objects.filter(
        assistant=assistant, access_hash='', code_expires_at__lt=timezone.now() - timedelta(days=1)).delete()
    code = secrets.token_urlsafe(32)
    connection = Connection.objects.create(
        tenant=assistant.tenant, assistant=assistant, client=client, authorized_by=actor.user, name=client.name,
        redirect_uri=redirect_uri, code_challenge=code_challenge, code_hash=hash_key(code),
        code_expires_at=timezone.now() + CODE_LIFETIME,
    )
    record(actor, 'connected', connection, ASSISTANTS_MANAGE)
    return code


def issue_tokens(connection):
    access_token = ACCESS_PREFIX + secrets.token_urlsafe(32)
    refresh_token = REFRESH_PREFIX + secrets.token_urlsafe(32)
    connection.access_hash = hash_key(access_token)
    connection.access_expires_at = timezone.now() + ACCESS_LIFETIME
    connection.refresh_hash = hash_key(refresh_token)
    connection.refreshed_at = timezone.now()
    connection.save()
    return {
        'access_token': access_token, 'token_type': 'Bearer', 'expires_in': int(ACCESS_LIFETIME.total_seconds()),
        'refresh_token': refresh_token,
    }


def end_connection(connection):
    connection.revoked_at = timezone.now()
    connection.save()


def exchange_code(client_id, code, redirect_uri, code_verifier):
    with transaction.atomic():
        connection = Connection.objects.select_for_update().filter(
            code_hash=hash_key(code), client__client_id=client_id, revoked_at=None).first()
        if connection is None:
            raise GrantError
        if connection.access_hash:
            # A repeated code may have been stolen, so what it created ends.
            end_connection(connection)
            tokens = None
        else:
            challenge = base64.urlsafe_b64encode(sha256(code_verifier.encode()).digest()).decode().rstrip('=')
            if (connection.code_expires_at < timezone.now() or connection.redirect_uri != redirect_uri
                    or not compare_digest(challenge, connection.code_challenge)):
                raise GrantError
            tokens = issue_tokens(connection)
    if tokens is None:
        raise GrantError
    return tokens


def refresh_connection(client_id, refresh_token):
    """Every renewal replaces the refresh token. The use of an old one ends the connection."""
    token_hash = hash_key(refresh_token)
    with transaction.atomic():
        connection = Connection.objects.select_for_update().filter(
            Q(refresh_hash=token_hash) | Q(previous_refresh_hash=token_hash),
            client__client_id=client_id, revoked_at=None).first()
        if connection is None or connection.is_expired:
            raise GrantError
        if connection.refresh_hash == token_hash:
            connection.previous_refresh_hash = token_hash
            tokens = issue_tokens(connection)
        elif connection.refreshed_at > timezone.now() - REFRESH_TOLERANCE:
            tokens = issue_tokens(connection)
        else:
            end_connection(connection)
            tokens = None
    if tokens is None:
        raise GrantError
    return tokens


def find_connection(access_token):
    """The connection that owns the token, even if it expired or was revoked. None for an unknown token."""
    return Connection.objects.filter(
        access_hash=hash_key(access_token)).select_related('assistant__user').first()


def use_connection(connection):
    """Whether the connection can be used now. Saves the time of use."""
    now = timezone.now()
    if not connection.is_active or connection.access_expires_at < now or not connection.assistant.user.is_active:
        return False
    Connection.objects.filter(uuid=connection.uuid).update(last_used_at=now, updated=now)
    return True


@transaction.atomic
def revoke_connection(actor, connection):
    require_permission(actor.user, ASSISTANTS_MANAGE, connection)
    if connection.revoked_at is None:
        end_connection(connection)
        record(actor, 'revoked', connection, ASSISTANTS_MANAGE)


def get_connections(assistant):
    """The ones that were completed by the application."""
    return Connection.objects.filter(assistant=assistant).exclude(access_hash='')
