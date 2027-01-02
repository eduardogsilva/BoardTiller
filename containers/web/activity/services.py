from django.db import models
from django.utils import timezone, translation
from django.utils.translation import gettext_noop

from activity.models import ActivityEntry
from automations.events import capture
from notifications.services import get_mentioned, notify


def display_value(target, name):
    """A field value as a person reads it. Dates use the ISO format, and choices use their label."""
    field = target._meta.get_field(name)
    if field.many_to_many:
        return ', '.join(sorted(str(related) for related in getattr(target, name).all()))
    value = getattr(target, name)
    if value is None:
        return ''
    if field.choices:
        return str(getattr(target, f'get_{name}_display')())
    if isinstance(field, models.BooleanField):
        return 'Yes' if value else 'No'
    if isinstance(value, list):
        return ', '.join(value)
    return value.isoformat() if hasattr(value, 'isoformat') else str(value)


def build_change(target, name, before=None, after=None):
    """One changed field. Labels and options are stored in English and translated when displayed."""
    change = {'field': name, 'label': str(target._meta.get_field(name).verbose_name).capitalize()}
    if name in target.activity_secret_fields:
        return change
    if before:
        change['before'] = before
    if after:
        change['after'] = after
    return change


def describe_fields(target, names, key):
    """The filled-in fields of an object that was created (key 'after') or deleted (key 'before')."""
    with translation.override('en'):
        values = {name: display_value(target, name) for name in names}
        return [build_change(target, name, **{key: value}) for name, value in values.items() if value]


def set_fields(target, values):
    """Sets the values that differ and returns their changes. Does not save."""
    changes = []
    with translation.override('en'):
        for name, value in values.items():
            if getattr(target, name) == value:
                continue
            before = display_value(target, name)
            setattr(target, name, value)
            changes.append(build_change(target, name, before, display_value(target, name)))
    return changes


def record(actor, action, target, permission, changes=(), **details):
    """Writes the activity entry of an action. Call it in the same transaction as the change.

    It also marks the board as updated, so open pages notice the change, notifies the people involved and starts the
    automations. The details are related objects, such as the added labels, which the entry stores only by name.
    """
    board = target.scope_board
    parent = target.follow_path(target.activity_parent_field)
    organization = target.scope_organization
    entry = ActivityEntry(
        tenant=target.tenant, organization=organization,
        user=actor.user, user_name=actor.name, user_is_assistant=actor.is_assistant,
        started_by_name=str(actor.starter or '') if actor.automation else '',
        origin=actor.origin, api_key_name=actor.api_key_name, ip_address=actor.ip_address or None,
        action=action, permission=permission, object_type=target._meta.model_name, object_uuid=target.uuid,
        object_name=str(target)[:250], changes=list(changes),
    )
    if parent:
        entry.parent_type = parent._meta.model_name
        entry.parent_uuid = parent.uuid
        entry.parent_name = str(parent)[:250]
    if board:
        entry.board_uuid = board.uuid
        entry.board_name = board.name
        type(board).objects.filter(uuid=board.uuid).update(updated=timezone.now())
    entry.save()
    if target._meta.model_name == 'comment':
        details['mentioned'] = get_mentioned(entry, target)
    notify(entry, target, details, actor.starter)
    if board:
        capture(actor, action, target, details, entry.changes)
    return entry


def record_account(actor, action, user, changes=()):
    """Sign-ins and changes of the user's own account. The user is None if the username does not exist."""
    return ActivityEntry.objects.create(
        tenant=getattr(user, 'tenant', None), user=user, user_name=str(user) if user else gettext_noop('Unknown user'),
        origin=actor.origin, ip_address=actor.ip_address or None, action=action, object_type='user',
        object_uuid=user.uuid if user else None, object_name=str(user) if user else '', changes=list(changes),
    )
