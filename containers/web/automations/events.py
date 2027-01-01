"""Finds which automations start with a change. Called for every activity entry, in the same transaction."""

from functools import partial

from django.db import transaction

from automations.models import Automation


def get_event_names(action, target, details, changes):
    """The triggers that a change corresponds to, with the values that the automation may require."""
    changed = {change['field']: change for change in changes}
    kind = target._meta.model_name
    events = {}
    if kind == 'card':
        if action == 'created':
            events['card_created'] = None
        if action == 'created' or (action == 'moved' and 'from_column' in details):
            events['column_entered'] = events['column_over'] = {target.column}
        if 'from_column' in details:
            events['column_left'] = {details['from_column']}
        if action in ('archived', 'restored'):
            events[f'card_{action}'] = None
        if action == 'updated':
            if 'completed' in changed:
                events['card_completed' if target.completed else 'card_reopened'] = None
            if 'title' in changed or 'description' in changed:
                events['card_edited'] = None
        if 'due_date' in changed:
            events['due_set' if target.due_date else 'due_removed'] = None
        for name, detail in (('label_added', 'added_labels'), ('label_removed', 'removed_labels'),
                             ('assignee_added', 'added_assignees'), ('assignee_removed', 'removed_assignees')):
            if details.get(detail):
                events[name] = set(details[detail])
    elif kind == 'checklistitem' and action == 'updated' and 'completed' in changed and target.completed:
        events['item_completed'] = None
        if not target.checklist.items.filter(completed=False).exists():
            events['checklist_completed'] = None
            if not type(target).objects.filter(checklist__card=target.checklist.card, completed=False).exists():
                events['checklists_completed'] = None
    elif kind == 'comment' and action == 'created':
        events['comment_added'] = None
        if details.get('mentioned'):
            events['mentioned'] = set(details['mentioned'])
    elif kind == 'column' and action == 'created':
        events['column_created'] = None
    return events


def capture(actor, action, target, details, changes):
    """The rules run after the transaction, so an automation that fails does not undo the change that started it.

    Changes made by an automation do not start others, which avoids loops.
    """
    if actor.automation or target._meta.model_name not in ('card', 'checklistitem', 'comment', 'column'):
        return
    rules = Automation.objects.filter(board=target.scope_board, type=Automation.Type.RULE, is_enabled=True)
    if not rules.exists():
        return
    events = {
        name: None if values is None else {str(value.uuid) for value in values}
        for name, values in get_event_names(action, target, details, changes).items()
    }
    if events:
        card = target if target._meta.model_name == 'card' else target.follow_path(target.activity_parent_field)
        transaction.on_commit(partial(start_rules, target.scope_board, card, actor.user, events), robust=True)


def start_rules(board, card, starter, events):
    from automations.engine import run
    for automation in Automation.objects.filter(board=board, type=Automation.Type.RULE, is_enabled=True):
        if matches(automation.trigger, events, board):
            run(automation, starter=starter, card=card)


def matches(trigger, events, board):
    from boards.services import displayed_cards
    name = trigger['type']
    if name not in events:
        return False
    expected = trigger.get('column') or trigger.get('label') or trigger.get('member')
    if expected and expected not in events[name]:
        return False
    if name == 'column_over':
        column = board.columns.filter(uuid=expected).first()
        return column is not None and displayed_cards(column).count() > trigger['number']
    return True
