from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone, translation
from django.utils.translation import gettext_lazy as _

from activity.services import describe_fields, record, set_fields
from automations.describe import Names, describe_actions, describe_conditions, describe_trigger
from automations.engine import get_next_run, run
from automations.models import Automation
from boards.models import Board, Label
from core.http import parse_uuid
from core.permissions import AUTOMATIONS_MANAGE, CARDS_MANAGE
from tenancy.access import require_permission
from tenancy.services import get_board_users

MAX_AUTOMATIONS = 50
# The values that identify something of the board.
REFERENCES = ('column', 'target', 'label', 'assignee', 'author', 'member', 'recipient')


def describe_configuration(automation):
    """What the automation does, in English, as the activity log stores it."""
    with translation.override('en'):
        names = Names(automation.board)
        return {
            'trigger': ('Trigger', describe_trigger(automation, names)),
            'conditions': ('Conditions', '; '.join(describe_conditions(automation, names))),
            'actions': ('Actions', '; '.join(describe_actions(automation, names))),
        }


def build_configuration_changes(before, after):
    changes = []
    for field, (label, new) in after.items():
        old = before[field][1] if before else ''
        if old != new:
            change = {'field': field, 'label': label, 'before': old, 'after': new}
            changes.append({key: value for key, value in change.items() if value})
    return changes


def activate(automation):
    """Starts counting from now, so nothing from the past runs."""
    now = timezone.now()
    automation.active_since = now
    automation.failures = 0
    automation.next_run_at = None
    if automation.type == Automation.Type.SCHEDULE:
        automation.next_run_at = get_next_run(automation.trigger, now.astimezone(automation.zone))


@transaction.atomic
def create_automation(actor, board, type, name, trigger, conditions, actions, is_enabled=True):
    require_permission(actor.user, AUTOMATIONS_MANAGE, board)
    Board.objects.select_for_update().get(uuid=board.uuid)
    if board.automations.count() >= MAX_AUTOMATIONS:
        raise ValidationError(_('A board can have at most %(count)d automations.') % {'count': MAX_AUTOMATIONS})
    automation = Automation(
        tenant=board.tenant, board=board, type=type, name=name, trigger=trigger, conditions=conditions,
        actions=actions, is_enabled=is_enabled, created_by=actor.user,
        timezone=actor.user.timezone or settings.TIME_ZONE, language=translation.get_language(),
    )
    activate(automation)
    automation.full_clean()
    automation.save()
    record(actor, 'created', automation, AUTOMATIONS_MANAGE, [
        *describe_fields(automation, ['name'], 'after'),
        *build_configuration_changes(None, describe_configuration(automation))])
    return automation


@transaction.atomic
def update_automation(actor, automation, values):
    require_permission(actor.user, AUTOMATIONS_MANAGE, automation)
    automation = Automation.objects.select_for_update().get(uuid=automation.uuid)
    before = describe_configuration(automation)
    simple = {name: values[name] for name in ('name', 'is_enabled') if name in values}
    changes = set_fields(automation, simple)
    for name in ('trigger', 'conditions', 'actions'):
        if name in values:
            setattr(automation, name, values[name])
    changes += build_configuration_changes(before, describe_configuration(automation))
    if changes:
        activate(automation)
        automation.full_clean()
        automation.save()
        record(actor, 'updated', automation, AUTOMATIONS_MANAGE, changes)
    return automation


@transaction.atomic
def delete_automation(actor, automation):
    require_permission(actor.user, AUTOMATIONS_MANAGE, automation)
    record(actor, 'deleted', automation, AUTOMATIONS_MANAGE, describe_fields(automation, ['name'], 'before'))
    automation.delete()


def duplicate_automation(actor, automation):
    return create_automation(
        actor, automation.board, automation.type, _('%(name)s (copy)') % {'name': automation.name[:90]},
        automation.trigger, automation.conditions, automation.actions, is_enabled=False)


def find_equivalents(source, target):
    """The columns, labels and members of another board with the same names, by the uuid of the original."""
    found = {}
    for items in (
            lambda board: board.columns.filter(archived_at=None), lambda board: Label.objects.filter(board=board)):
        by_name = {item.name.casefold(): str(item.uuid) for item in items(target)}
        found.update({str(item.uuid): by_name.get(item.name.casefold()) for item in items(source)})
    members = {str(user.uuid) for user in get_board_users(target)}
    found.update({
        str(user.uuid): str(user.uuid) if str(user.uuid) in members else None for user in get_board_users(source)})
    return found


def duplicate_to_board(actor, automation, board):
    """Copies the automation to another board, where each column and label is found by its name."""
    equivalents, names, missing = find_equivalents(automation.board, board), Names(automation.board), []

    def translate(values):
        copied = dict(values)
        for name in REFERENCES:
            value = values.get(name)
            # The other values are options, such as "everyone".
            if value and parse_uuid(value):
                copied[name] = equivalents.get(value)
                if copied[name] is None:
                    missing.append(names.get(name, value))
        return copied

    trigger, conditions = translate(automation.trigger), translate(automation.conditions)
    actions = [translate(values) for values in automation.actions]
    if missing:
        raise ValidationError(_('Not available in the board %(board)s: %(names)s.') % {
            'board': board.name, 'names': ', '.join(dict.fromkeys(missing))})
    return create_automation(
        actor, board, automation.type, automation.name, trigger, conditions, actions, is_enabled=False)


def start(actor, automation, card=None):
    """Runs a button, or a scheduled automation before its time."""
    is_button = automation.type in (Automation.Type.CARD_BUTTON, Automation.Type.BOARD_BUTTON)
    require_permission(actor.user, CARDS_MANAGE if is_button else AUTOMATIONS_MANAGE, automation.board)
    if (automation.type == Automation.Type.CARD_BUTTON) != (card is not None) or automation.type in (
            Automation.Type.RULE, Automation.Type.DUE):
        raise ValidationError(_('This automation cannot be started here.'))
    if is_button and not automation.is_enabled:
        raise ValidationError(_('This automation is disabled.'))
    if card and card.scope_board != automation.board:
        raise ValidationError(_('This automation belongs to another board.'))
    return run(automation, starter=actor.user, card=card)
