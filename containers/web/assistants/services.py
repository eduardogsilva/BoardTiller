import secrets
import uuid
from hashlib import sha256

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from activity.services import describe_fields, record, set_fields
from assistants.models import ApiKey, Assistant
from core.permissions import ASSISTANTS_MANAGE
from tenancy.access import require_permission

KEY_PREFIX = 'bt_'


def hash_key(key):
    # The key is random and long, so a fast hash is enough.
    return sha256(key.encode()).hexdigest()


@transaction.atomic
def save_assistant(actor, assistant, name, color, description):
    """Creates an assistant in the user's own account, or changes an existing one."""
    if assistant is None:
        user_model = get_user_model()
        user = user_model(
            username=f'assistant-{uuid.uuid4()}', name=name, color=color, kind=user_model.Kind.ASSISTANT)
        user.set_unusable_password()
        user.save()
        assistant = Assistant.objects.create(
            tenant=actor.user.tenant, user=user, created_by=actor.user, description=description,
        )
        record(actor, 'created', assistant, ASSISTANTS_MANAGE, describe_fields(assistant, ['description'], 'after'))
        return assistant
    require_permission(actor.user, ASSISTANTS_MANAGE, assistant)
    user = assistant.user
    user_changes = []
    if user.name != name:
        user_changes.append({'field': 'name', 'label': 'Name', 'before': user.name, 'after': name})
    if user.color != color:
        user_changes.append({'field': 'color', 'label': 'Color', 'before': user.color, 'after': color})
    user.name = name
    user.color = color
    changes = user_changes + set_fields(assistant, {'description': description})
    if changes:
        user.save()
        assistant.save()
        record(actor, 'updated', assistant, ASSISTANTS_MANAGE, changes)
    return assistant


@transaction.atomic
def delete_assistant(actor, assistant):
    require_permission(actor.user, ASSISTANTS_MANAGE, assistant)
    record(actor, 'deleted', assistant, ASSISTANTS_MANAGE, describe_fields(assistant, ['description'], 'before'))
    assistant.user.delete()


@transaction.atomic
def create_api_key(actor, assistant, name, expires_at):
    """Returns the key object and the full key, which is not stored and cannot be shown again."""
    require_permission(actor.user, ASSISTANTS_MANAGE, assistant)
    full_key = KEY_PREFIX + secrets.token_urlsafe(32)
    api_key = ApiKey.objects.create(
        tenant=assistant.tenant, assistant=assistant, name=name, expires_at=expires_at,
        prefix=full_key[:8], key_hash=hash_key(full_key),
    )
    record(actor, 'created', api_key, ASSISTANTS_MANAGE, describe_fields(api_key, ['name', 'expires_at'], 'after'))
    return api_key, full_key


@transaction.atomic
def revoke_api_key(actor, api_key):
    require_permission(actor.user, ASSISTANTS_MANAGE, api_key)
    if api_key.revoked_at is None:
        api_key.revoked_at = timezone.now()
        api_key.save()
        record(actor, 'revoked', api_key, ASSISTANTS_MANAGE)


def authenticate_key(full_key):
    """The active key object for the full key, or None."""
    api_key = ApiKey.objects.filter(key_hash=hash_key(full_key)).select_related('assistant__user').first()
    if api_key is None or not api_key.is_active or not api_key.assistant.user.is_active:
        return None
    now = timezone.now()
    ApiKey.objects.filter(uuid=api_key.uuid).update(last_used_at=now, updated=now)
    return api_key
