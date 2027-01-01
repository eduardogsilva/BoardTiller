"""The triggers and actions of automations, with the values that each one uses."""

from dataclasses import dataclass

from django.utils.translation import gettext_lazy as _


@dataclass(frozen=True)
class Option:
    label: str
    # Names of the values, in the order of the form.
    values: tuple = ()
    # The ones that cannot be empty.
    required: tuple = ()
    group: str = ''
    # Triggers: whether they have a card. Actions: whether they change a card.
    has_card: bool = True


TRIGGERS = {
    'card_created': Option(_('A card is created'), group=_('Cards')),
    'column_entered': Option(_('A card enters a column'), ('column',), group=_('Cards')),
    'column_left': Option(_('A card leaves a column'), ('column',), group=_('Cards')),
    'card_completed': Option(_('A card is completed'), group=_('Cards')),
    'card_reopened': Option(_('A card is reopened'), group=_('Cards')),
    'card_archived': Option(_('A card is archived'), group=_('Cards')),
    'card_restored': Option(_('A card is restored'), group=_('Cards')),
    'card_edited': Option(_('The title or description is changed'), group=_('Cards')),
    'label_added': Option(_('A label is added'), ('label',), group=_('Labels and assignees')),
    'label_removed': Option(_('A label is removed'), ('label',), group=_('Labels and assignees')),
    'assignee_added': Option(_('Someone is assigned'), ('member',), group=_('Labels and assignees')),
    'assignee_removed': Option(_('Someone is unassigned'), ('member',), group=_('Labels and assignees')),
    'due_set': Option(_('A due date is set or changed'), group=_('Dates')),
    'due_removed': Option(_('A due date is removed'), group=_('Dates')),
    'item_completed': Option(_('A checklist item is completed'), group=_('Checklists')),
    'checklist_completed': Option(_('A checklist is completed'), group=_('Checklists')),
    'checklists_completed': Option(_('All checklists of a card are completed'), group=_('Checklists')),
    'comment_added': Option(_('A comment is added'), group=_('Comments')),
    'mentioned': Option(_('Someone is mentioned'), ('member',), group=_('Comments')),
    'column_created': Option(_('A column is created'), group=_('Columns'), has_card=False),
    'column_over': Option(
        _('A column exceeds a number of cards'), ('column', 'number'), ('column', 'number'), group=_('Columns')),
}

ACTIONS = {
    'move_card': Option(_('Move the card'), ('column', 'position'), ('column',), _('Cards')),
    'complete_card': Option(_('Complete the card'), group=_('Cards')),
    'reopen_card': Option(_('Reopen the card'), group=_('Cards')),
    'archive_card': Option(_('Archive the card'), group=_('Cards')),
    'set_title': Option(_('Change the title'), ('title',), ('title',), _('Cards')),
    'set_description': Option(_('Change the description'), ('text',), group=_('Cards')),
    'create_card': Option(_('Create a card'), ('column', 'title', 'text'), ('column', 'title'), _('Cards'), False),
    'add_label': Option(_('Add a label'), ('label',), ('label',), _('Labels and assignees')),
    'remove_label': Option(_('Remove labels'), ('label',), group=_('Labels and assignees')),
    'assign': Option(_('Assign'), ('member',), ('member',), _('Labels and assignees')),
    'unassign': Option(_('Unassign'), ('member',), group=_('Labels and assignees')),
    'set_due': Option(_('Set the due date'), ('day', 'number'), ('day',), _('Dates')),
    'shift_due': Option(_('Postpone the due date'), ('number',), ('number',), _('Dates')),
    'remove_due': Option(_('Remove the due date'), group=_('Dates')),
    'set_start': Option(_('Set the start date'), ('day', 'number'), ('day',), _('Dates')),
    'add_checklist': Option(_('Add a checklist'), ('title', 'items'), ('title',), _('Checklists')),
    'complete_items': Option(_('Complete all checklist items'), group=_('Checklists')),
    'reopen_items': Option(_('Reopen all checklist items'), group=_('Checklists')),
    'remove_checklist': Option(_('Remove a checklist'), ('title',), ('title',), _('Checklists')),
    'comment': Option(_('Comment'), ('text',), ('text',), _('Communication')),
    'notify': Option(_('Send a notification'), ('recipient', 'text'), ('recipient', 'text'), _('Communication'), False),
    'email_report': Option(
        _('Email the matching cards'), ('recipient',), ('recipient',), _('Communication'), False),
    'sort_column': Option(_('Sort the cards of a column'), ('column', 'sort'), ('column', 'sort'), _('Columns'), False),
    'move_cards': Option(_('Move all cards of a column'), ('column', 'target'), ('column', 'target'), _('Columns'), False),
    'archive_cards': Option(_('Archive all cards of a column'), ('column',), ('column',), _('Columns'), False),
}

VARIABLES = ['date', 'time', 'weekday', 'month', 'year', 'member', 'card', 'column', 'board', 'due_date']
WEEKDAYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
