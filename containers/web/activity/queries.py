from activity.models import ActivityEntry
from core.permissions import ASSISTANTS_MANAGE, MEMBERS_MANAGE
from tenancy.access import user_can

RESTRICTED_PERMISSIONS = [MEMBERS_MANAGE, ASSISTANTS_MANAGE]


def get_visible_entries(user, target, condition):
    """Entries of an object the user can already see. Those about access are only for those who manage it."""
    entries = ActivityEntry.objects.filter(condition, tenant=target.tenant).select_related('user', 'organization')
    if not user_can(user, MEMBERS_MANAGE, target):
        entries = entries.exclude(permission__in=RESTRICTED_PERMISSIONS)
    return entries
