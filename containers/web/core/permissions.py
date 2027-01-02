"""Permission codes and the fixed roles that group them."""

from django.db import models
from django.utils.translation import gettext_lazy as _

ORGANIZATIONS_VIEW = 'organizations.view'
ORGANIZATIONS_MANAGE = 'organizations.manage'
ORGANIZATIONS_TRANSFER = 'organizations.transfer'
MEMBERS_MANAGE = 'members.manage'
ASSISTANTS_MANAGE = 'assistants.manage'
INTEGRATIONS_MANAGE = 'integrations.manage'
ACTIVITY_VIEW = 'activity.view'
BOARDS_VIEW = 'boards.view'
BOARDS_CREATE = 'boards.create'
BOARDS_MANAGE = 'boards.manage'
COLUMNS_MANAGE = 'columns.manage'
AUTOMATIONS_MANAGE = 'automations.manage'
LABELS_MANAGE = 'labels.manage'
EPICS_MANAGE = 'epics.manage'
SPRINTS_MANAGE = 'sprints.manage'
CARDS_MANAGE = 'cards.manage'
COMMENTS_MANAGE = 'comments.manage'


class RoleChoices(models.TextChoices):
    READ_ONLY = 'read_only', _('Read only')
    EDITOR = 'editor', _('Editor')
    ADMIN = 'admin', _('Admin')


READ_ONLY_PERMISSIONS = frozenset({ORGANIZATIONS_VIEW, BOARDS_VIEW})
EDITOR_PERMISSIONS = READ_ONLY_PERMISSIONS | {
    COLUMNS_MANAGE, LABELS_MANAGE, EPICS_MANAGE, SPRINTS_MANAGE, CARDS_MANAGE, COMMENTS_MANAGE,
}
ADMIN_PERMISSIONS = EDITOR_PERMISSIONS | {
    ORGANIZATIONS_MANAGE, MEMBERS_MANAGE, ACTIVITY_VIEW, BOARDS_CREATE, BOARDS_MANAGE,
    AUTOMATIONS_MANAGE, INTEGRATIONS_MANAGE,
}
# Never granted by a role. An API key opens every place shared with its assistant, even those an Admin cannot see.
OWNER_PERMISSIONS = ADMIN_PERMISSIONS | {ASSISTANTS_MANAGE, ORGANIZATIONS_TRANSFER}
ROLE_PERMISSIONS = {
    RoleChoices.READ_ONLY: READ_ONLY_PERMISSIONS,
    RoleChoices.EDITOR: EDITOR_PERMISSIONS,
    RoleChoices.ADMIN: ADMIN_PERMISSIONS,
}
# From the lowest to the highest.
ROLE_ORDER = [RoleChoices.READ_ONLY, RoleChoices.EDITOR, RoleChoices.ADMIN]

# Never granted to assistants, whatever their role.
ASSISTANT_DENIED_PERMISSIONS = frozenset({
    ORGANIZATIONS_MANAGE, ORGANIZATIONS_TRANSFER, MEMBERS_MANAGE, ASSISTANTS_MANAGE, ACTIVITY_VIEW,
    AUTOMATIONS_MANAGE, INTEGRATIONS_MANAGE,
})
# An automation changes only what is inside its board.
AUTOMATION_PERMISSIONS = frozenset({COLUMNS_MANAGE, LABELS_MANAGE, CARDS_MANAGE, COMMENTS_MANAGE})


def roles_granting(permission):
    if permission not in OWNER_PERMISSIONS:
        raise ValueError(f'Unknown permission code: {permission}')
    return [role for role, permissions in ROLE_PERMISSIONS.items() if permission in permissions]
