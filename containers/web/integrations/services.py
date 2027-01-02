"""Creates, changes and revokes the integrations of a board. Only its administrators can call these functions."""

import secrets
import uuid

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone, translation
from django.utils.translation import gettext_lazy as _

from activity.services import describe_fields, record, set_fields
from assistants.services import hash_key
from core.permissions import CARDS_MANAGE, INTEGRATIONS_MANAGE
from integrations.catalog import ACTIONS_REQUIRING_READ, BoardPermission, ColumnAction, WebhookEvent
from integrations.models import ColumnGrant, Integration
from tenancy.access import require_permission
from tenancy.services import unassign

INTEGRATION_KEY_PREFIX = 'btk_'
WEBHOOK_SECRET_PREFIX = 'whsec_'
PREFIX_LENGTH = 9


def describe_choices(choices, values):
    """In English, in the order of the options, as the activity log stores them."""
    with translation.override('en'):
        return ', '.join(str(label) for value, label in choices.choices if value in values)


def build_change(field, label, before, after):
    change = {'field': field, 'label': label, 'before': before, 'after': after}
    return {key: value for key, value in change.items() if value or key in ('field', 'label')}


def generate_key(integration):
    """Sets a new key and returns it. Only its hash is stored, so it cannot be displayed again."""
    full_key = INTEGRATION_KEY_PREFIX + secrets.token_urlsafe(32)
    integration.prefix = full_key[:PREFIX_LENGTH]
    integration.key_hash = hash_key(full_key)
    integration.key_created_at = timezone.now()
    integration.revoked_at = None
    integration.last_used_at = None
    integration.last_address = None
    integration.known_networks = []
    return full_key


def lock(integration):
    return Integration.objects.select_for_update(of=['self']).select_related('user', 'board').get(
        uuid=integration.uuid)


def check_grants(grants):
    for column, actions in grants.items():
        if ColumnAction.READ not in actions and any(action in actions for action in ACTIONS_REQUIRING_READ):
            raise ValidationError(
                _('Edit and Move out require Read in the column "%(name)s".'), params={'name': column.name})


@transaction.atomic
def save_integration(
        actor, board, integration, *, name, color, description, expires_at, allowed_addresses, permissions, grants):
    """Creates an integration or changes an existing one. Returns it and, for a new one, its full key.

    The grants are the actions by column. Columns that are not included keep the ones they have.
    """
    require_permission(actor.user, INTEGRATIONS_MANAGE, integration or board)
    check_grants(grants)
    permissions = [code for code in BoardPermission.values if code in permissions]
    values = {'description': description, 'expires_at': expires_at, 'allowed_addresses': allowed_addresses}
    if integration is None:
        user_model = get_user_model()
        user = user_model(
            username=f'integration-{uuid.uuid4()}', name=name, color=color, kind=user_model.Kind.INTEGRATION)
        user.set_unusable_password()
        user.save()
        integration = Integration(
            tenant=board.tenant, board=board, user=user, created_by=actor.user, permissions=permissions, **values)
        full_key = generate_key(integration)
        integration.save()
        changes = describe_fields(integration, list(values), 'after')
        if permissions:
            changes.append(build_change(
                'permissions', 'Board permissions', '', describe_choices(BoardPermission, permissions)))
        changes += save_grants(integration, grants)
        record(actor, 'created', integration, INTEGRATIONS_MANAGE, changes)
        return integration, full_key
    integration = lock(integration)
    user = integration.user
    changes = [
        build_change(field, label, getattr(user, field), value)
        for field, label, value in (('name', 'Name', name), ('color', 'Color', color)) if getattr(user, field) != value]
    user.name, user.color = name, color
    previous = integration.permissions
    was_assignable = BoardPermission.ASSIGNABLE in previous
    changes += set_fields(integration, values)
    if previous != permissions:
        integration.permissions = permissions
        changes.append(build_change(
            'permissions', 'Board permissions', describe_choices(BoardPermission, previous),
            describe_choices(BoardPermission, permissions)))
    changes += save_grants(integration, grants)
    if changes:
        user.save()
        integration.save()
        record(actor, 'updated', integration, INTEGRATIONS_MANAGE, changes)
    if was_assignable and BoardPermission.ASSIGNABLE not in permissions:
        unassign(actor, integration.board, user, CARDS_MANAGE)
    return integration, ''


def save_grants(integration, grants):
    """Returns one change for each column whose actions are different."""
    current = {grant.column: grant for grant in integration.column_grants.select_related('column')}
    changes = []
    for column, actions in grants.items():
        actions = [action for action in ColumnAction.values if action in actions]
        grant = current.get(column)
        previous = grant.actions if grant else []
        if actions == previous:
            continue
        if not actions:
            grant.delete()
        else:
            grant = grant or ColumnGrant(tenant=integration.tenant, integration=integration, column=column)
            grant.actions = actions
            grant.full_clean()
            grant.save()
        changes.append(build_change(
            f'column:{column.uuid}', column.name, describe_choices(ColumnAction, previous),
            describe_choices(ColumnAction, actions)))
    return changes


@transaction.atomic
def replace_key(actor, integration):
    """The previous key stops working immediately. A revoked integration becomes active again."""
    require_permission(actor.user, INTEGRATIONS_MANAGE, integration)
    integration = lock(integration)
    full_key = generate_key(integration)
    integration.save()
    record(actor, 'regenerated', integration, INTEGRATIONS_MANAGE)
    return integration, full_key


@transaction.atomic
def revoke_integration(actor, integration):
    require_permission(actor.user, INTEGRATIONS_MANAGE, integration)
    integration = lock(integration)
    if integration.revoked_at is None:
        revoke(actor, integration)


def revoke(actor, integration):
    """Without checking the permission, for a transfer of the organization."""
    integration.revoked_at = timezone.now()
    integration.save()
    record(actor, 'revoked', integration, INTEGRATIONS_MANAGE)
    unassign(actor, integration.board, integration.user, CARDS_MANAGE)


@transaction.atomic
def delete_integration(actor, integration):
    require_permission(actor.user, INTEGRATIONS_MANAGE, integration)
    integration = lock(integration)
    unassign(actor, integration.board, integration.user, CARDS_MANAGE)
    record(actor, 'deleted', integration, INTEGRATIONS_MANAGE, describe_fields(
        integration, ['description', 'expires_at', 'allowed_addresses'], 'before'))
    integration.delete()


def delete_user_of(sender, instance, **kwargs):
    """Also runs when the board or the account is deleted."""
    get_user_model().objects.filter(pk=instance.user_id).delete()


@transaction.atomic
def save_webhook(actor, integration, url, events):
    """Returns the signing secret when it is new. Without an address, the webhook is removed."""
    require_permission(actor.user, INTEGRATIONS_MANAGE, integration)
    integration = lock(integration)
    secret = ''
    changes = set_fields(integration, {'webhook_url': url})
    if url and not integration.webhook_secret:
        secret = WEBHOOK_SECRET_PREFIX + secrets.token_urlsafe(32)
        integration.webhook_secret = secret
    if not url:
        events, integration.webhook_secret = [], ''
    if integration.webhook_events != events:
        changes.append(build_change(
            'webhook_events', 'Webhook events', describe_choices(WebhookEvent, integration.webhook_events),
            describe_choices(WebhookEvent, events)))
        integration.webhook_events = events
    if changes:
        integration.full_clean()
        integration.save()
        record(actor, 'updated', integration, INTEGRATIONS_MANAGE, changes)
    return secret


@transaction.atomic
def replace_webhook_secret(actor, integration):
    require_permission(actor.user, INTEGRATIONS_MANAGE, integration)
    integration = lock(integration)
    if not integration.webhook_url:
        raise ValidationError(_('Set the webhook address first.'))
    integration.webhook_secret = WEBHOOK_SECRET_PREFIX + secrets.token_urlsafe(32)
    integration.save()
    record(actor, 'updated', integration, INTEGRATIONS_MANAGE, [
        {'field': 'webhook_secret', 'label': 'Signing secret'}])
    return integration.webhook_secret


def revoke_for_transfer(actor, organization):
    """The previous owner may have a copy of the keys, and the webhooks would send them the content of the cards."""
    for integration in Integration.objects.select_for_update(of=['self']).select_related('user', 'board').filter(
            board__organization=organization):
        integration.webhook_url, integration.webhook_secret, integration.webhook_events = '', '', []
        if integration.revoked_at is None:
            revoke(actor, integration)
        else:
            integration.save()
