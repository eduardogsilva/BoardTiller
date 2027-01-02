"""What an integration can be allowed to do, and the API requests that each permission opens."""

from django.db import models
from django.utils.translation import gettext_lazy as _


class ColumnAction(models.TextChoices):
    READ = 'read', _('Read')
    CREATE = 'create', _('Create')
    EDIT = 'edit', _('Edit')
    MOVE_OUT = 'move_out', _('Move out')
    MOVE_IN = 'move_in', _('Move in')


class BoardPermission(models.TextChoices):
    BOARD_READ = 'board.read', _('View board details')
    COMMENTS = 'comments.manage', _('Add comments')
    CHECKLISTS = 'checklists.manage', _('Edit checklists')
    TABLES = 'tables.manage', _('Edit tables')
    ATTACHMENTS = 'attachments.manage', _('Add and delete attachments')
    ASSIGN = 'cards.assign', _('Assign members')
    ARCHIVE = 'cards.archive', _('Archive and restore cards')
    DELETE = 'cards.delete', _('Delete archived cards')
    ASSIGNABLE = 'assignable', _('Can be assigned to cards')


PERMISSION_HELP = {
    BoardPermission.BOARD_READ: _('Columns, labels, members and instructions. Cards depend on the columns below.'),
    BoardPermission.COMMENTS: _('In columns with Read.'),
    BoardPermission.CHECKLISTS: _('In columns with Edit.'),
    BoardPermission.TABLES: _('In columns with Edit.'),
    BoardPermission.ATTACHMENTS: _('In columns with Edit.'),
    BoardPermission.ASSIGN: _('When creating or editing cards.'),
    BoardPermission.ARCHIVE: _('In columns with Edit.'),
    BoardPermission.DELETE: _('In columns with Edit.'),
    BoardPermission.ASSIGNABLE: _('Members can select this integration as an assignee.'),
}

# These need to know the card, and editing also needs its version.
ACTIONS_REQUIRING_READ = (ColumnAction.EDIT, ColumnAction.MOVE_OUT)


class WebhookEvent(models.TextChoices):
    ASSIGNED = 'card.assigned', _('Assigned to a card')
    MENTIONED = 'card.mentioned', _('Mentioned in a comment')
    COMMENTED = 'card.commented', _('New comment on its cards')
    CHANGED = 'card.changed', _('Other changes to its cards')


# The action of a request that only identifies the key.
IDENTITY = 'identity'
READ_CARDS = 'cards.read'
CREATE_CARDS = 'cards.create'
EDIT_CARDS = 'cards.edit'
MOVE_CARDS = 'cards.move'

# What each action requires in the column of the card.
COLUMN_REQUIREMENTS = {
    READ_CARDS: ColumnAction.READ,
    CREATE_CARDS: ColumnAction.CREATE,
    EDIT_CARDS: ColumnAction.EDIT,
    MOVE_CARDS: ColumnAction.MOVE_OUT,
    BoardPermission.COMMENTS: ColumnAction.READ,
    BoardPermission.CHECKLISTS: ColumnAction.EDIT,
    BoardPermission.TABLES: ColumnAction.EDIT,
    BoardPermission.ATTACHMENTS: ColumnAction.EDIT,
    BoardPermission.ARCHIVE: ColumnAction.EDIT,
    BoardPermission.DELETE: ColumnAction.EDIT,
}

# The only requests of the API available to integrations, with the addresses as the API documents them. Any other one is
# refused, including those created later.
ROUTES = {
    ('GET', 'me'): IDENTITY,
    ('GET', 'me/cards'): READ_CARDS,
    ('GET', 'boards'): BoardPermission.BOARD_READ,
    ('GET', 'boards/{uuid}'): BoardPermission.BOARD_READ,
    ('GET', 'cards'): READ_CARDS,
    ('GET', 'cards/{uuid}'): READ_CARDS,
    ('GET', 'cards/{uuid}/table'): READ_CARDS,
    ('GET', 'attachments/{uuid}/content'): READ_CARDS,
    ('GET', 'attachments/{uuid}/text'): READ_CARDS,
    ('POST', 'columns/{uuid}/cards'): CREATE_CARDS,
    ('PATCH', 'cards/{uuid}'): EDIT_CARDS,
    ('POST', 'cards/{uuid}/move'): MOVE_CARDS,
    ('POST', 'cards/{uuid}/comments'): BoardPermission.COMMENTS,
    ('PATCH', 'comments/{uuid}'): BoardPermission.COMMENTS,
    ('DELETE', 'comments/{uuid}'): BoardPermission.COMMENTS,
    ('POST', 'cards/{uuid}/checklists'): BoardPermission.CHECKLISTS,
    ('PATCH', 'checklists/{uuid}'): BoardPermission.CHECKLISTS,
    ('DELETE', 'checklists/{uuid}'): BoardPermission.CHECKLISTS,
    ('POST', 'checklists/{uuid}/items'): BoardPermission.CHECKLISTS,
    ('PATCH', 'checklist-items/{uuid}'): BoardPermission.CHECKLISTS,
    ('DELETE', 'checklist-items/{uuid}'): BoardPermission.CHECKLISTS,
    ('POST', 'cards/{uuid}/table'): BoardPermission.TABLES,
    ('PATCH', 'tables/{uuid}'): BoardPermission.TABLES,
    ('DELETE', 'tables/{uuid}'): BoardPermission.TABLES,
    ('POST', 'tables/{uuid}/columns'): BoardPermission.TABLES,
    ('PATCH', 'table-columns/{uuid}'): BoardPermission.TABLES,
    ('DELETE', 'table-columns/{uuid}'): BoardPermission.TABLES,
    ('POST', 'tables/{uuid}/rows'): BoardPermission.TABLES,
    ('PATCH', 'table-rows/{uuid}'): BoardPermission.TABLES,
    ('DELETE', 'table-rows/{uuid}'): BoardPermission.TABLES,
    ('POST', 'cards/{uuid}/attachments'): BoardPermission.ATTACHMENTS,
    ('POST', 'cards/{uuid}/attachments/base64'): BoardPermission.ATTACHMENTS,
    ('DELETE', 'attachments/{uuid}'): BoardPermission.ATTACHMENTS,
    ('POST', 'cards/{uuid}/archive'): BoardPermission.ARCHIVE,
    ('POST', 'cards/{uuid}/restore'): BoardPermission.ARCHIVE,
    ('DELETE', 'cards/{uuid}'): BoardPermission.DELETE,
}
