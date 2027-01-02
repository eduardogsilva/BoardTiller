from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from activity.services import describe_fields, record, record_account, set_fields
from assistants.models import Assistant
from boards.models import Board, Card
from core.permissions import (
    ASSISTANTS_MANAGE, BOARDS_VIEW, MEMBERS_MANAGE, ORGANIZATIONS_MANAGE, ROLE_ORDER, RoleChoices,
)
from integrations.catalog import BoardPermission
from integrations.models import Integration
from tenancy.access import require_permission, user_can
from tenancy.models import Organization, RoleAssignment, Tenant

DEFAULT_ORGANIZATION_NAME = 'Personal'


@transaction.atomic
def create_account(actor, user):
    """The account of a new person, which always starts with one organization."""
    tenant = Tenant.objects.create(owner=user)
    record_account(actor, 'signed_up', user)
    organization = Organization.objects.create(tenant=tenant, name=DEFAULT_ORGANIZATION_NAME)
    record(actor, 'created', organization, ORGANIZATIONS_MANAGE, describe_fields(organization, ['name'], 'after'))
    return tenant


@transaction.atomic
def save_organization(actor, organization, name):
    """Creates an organization in the user's own account, or renames an existing one."""
    if organization is None:
        organization = Organization(tenant=actor.user.tenant, name=name)
        organization.full_clean()
        organization.save()
        record(actor, 'created', organization, ORGANIZATIONS_MANAGE, describe_fields(organization, ['name'], 'after'))
        return organization
    require_permission(actor.user, ORGANIZATIONS_MANAGE, organization)
    changes = set_fields(organization, {'name': name})
    if changes:
        organization.full_clean()
        organization.save()
        record(actor, 'updated', organization, ORGANIZATIONS_MANAGE, changes)
    return organization


@transaction.atomic
def delete_organization(actor, organization):
    require_permission(actor.user, ORGANIZATIONS_MANAGE, organization)
    Tenant.objects.select_for_update().get(uuid=organization.tenant.uuid)
    if Organization.objects.filter(tenant=organization.tenant).count() == 1:
        raise ValidationError(_('The last organization of an account cannot be deleted.'))
    for board in organization.boards.all():
        record(actor, 'deleted', board, ORGANIZATIONS_MANAGE, describe_fields(board, ['name', 'description'], 'before'))
    record(actor, 'deleted', organization, ORGANIZATIONS_MANAGE, describe_fields(organization, ['name'], 'before'))
    organization.delete()


@transaction.atomic
def delete_account(actor, user):
    """Deletes a person and everything in the account. Blocked while other people have access to it."""
    tenant = user.tenant
    if RoleAssignment.objects.filter(tenant=tenant, user__kind=user.Kind.PERSON).exists():
        raise ValidationError(_('Remove the other people from your organizations and boards first.'))
    get_user_model().objects.filter(assistant__tenant=tenant).delete()
    user.delete()


def get_scope_filter(scope):
    return {'board': scope} if isinstance(scope, Board) else {'organization': scope}


def get_members(scope):
    """Who has access to an organization or board, with the origin of each role."""
    owner = scope.tenant.owner
    members = {owner.uuid: {'user': owner, 'role_label': _('Owner'), 'is_owner': True}}
    assignments = RoleAssignment.objects.filter(organization=scope.scope_organization).select_related('user')
    for assignment in assignments:
        members[assignment.user.uuid] = {
            'user': assignment.user, 'role': assignment.role, 'role_label': assignment.get_role_display(),
            'assignment': assignment, 'is_inherited': isinstance(scope, Board),
        }
    if isinstance(scope, Board):
        for assignment in RoleAssignment.objects.filter(board=scope).select_related('user'):
            inherited = members.get(assignment.user.uuid)
            if inherited and ROLE_ORDER.index(inherited['role']) >= ROLE_ORDER.index(assignment.role):
                continue
            members[assignment.user.uuid] = {
                'user': assignment.user, 'role': assignment.role, 'role_label': assignment.get_role_display(),
                'assignment': assignment, 'is_inherited': False,
            }
        for integration in Integration.objects.filter(board=scope, revoked_at=None).select_related('user'):
            members[integration.user.uuid] = {
                'user': integration.user, 'role': 'integration', 'role_label': _('Integration'),
                'integration': integration, 'is_inherited': False,
            }
    return sorted(members.values(), key=lambda member: (not member.get('is_owner'), str(member['user']).lower()))


def get_board_users(board):
    return [member['user'] for member in get_members(board)]


def get_assignable_users(board):
    """An integration can only be assigned to cards if its permissions include it."""
    return [
        member['user'] for member in get_members(board)
        if 'integration' not in member or BoardPermission.ASSIGNABLE in member['integration'].permissions]


@transaction.atomic
def grant_role(actor, scope, user, role):
    """Gives a role in an organization or board, or changes the role the user already has there."""
    require_permission(actor.user, MEMBERS_MANAGE, scope)
    role = RoleChoices(role)
    if user == scope.tenant.owner:
        raise ValidationError(_('The owner already has full access.'))
    if user.is_assistant and not get_shareable_assistants(actor.user, scope).filter(user=user).exists():
        raise ValidationError(_('You cannot share content with this assistant.'))
    if isinstance(scope, Board):
        inherited = RoleAssignment.objects.filter(organization=scope.organization, user=user).first()
        if inherited and ROLE_ORDER.index(inherited.role) >= ROLE_ORDER.index(role):
            raise ValidationError(
                _('%(name)s already has the %(role)s role from the organization. Select a higher role.'),
                params={'name': user, 'role': inherited.get_role_display()},
            )
    assignment = RoleAssignment.objects.select_for_update().filter(user=user, **get_scope_filter(scope)).first()
    if assignment is None:
        assignment = RoleAssignment.objects.create(tenant=scope.tenant, user=user, role=role, **get_scope_filter(scope))
        record(actor, 'shared', assignment, MEMBERS_MANAGE, describe_fields(assignment, ['role'], 'after'))
        return assignment
    changes = set_fields(assignment, {'role': role})
    if changes:
        assignment.save()
        record(actor, 'updated', assignment, MEMBERS_MANAGE, changes)
    return assignment


@transaction.atomic
def revoke_role(actor, scope, assignment):
    """Removes a role. People can also remove their own."""
    if assignment.user != actor.user or actor.user.is_assistant:
        require_permission(actor.user, MEMBERS_MANAGE, scope)
    user = assignment.user
    record(actor, 'unshared', assignment, MEMBERS_MANAGE, describe_fields(assignment, ['role'], 'before'))
    assignment.delete()
    boards = [scope] if isinstance(scope, Board) else list(scope.boards.all())
    remove_lost_assignees(actor, boards, [user])


def remove_lost_assignees(actor, boards, users):
    """Unassigns users from the cards of boards they can no longer see."""
    for board in boards:
        for user in users:
            # An integration never leaves its board.
            if not user.is_integration and not user_can(user, BOARDS_VIEW, board):
                unassign(actor, board, user, MEMBERS_MANAGE)


def unassign(actor, board, user, permission):
    for card in Card.objects.filter(column__board=board, assignees=user):
        before = describe_fields(card, ['assignees'], 'before')[0]
        card.assignees.remove(user)
        card.version += 1
        card.save()
        after = describe_fields(card, ['assignees'], 'after')
        record(actor, 'updated', card, permission, [{**before, **(after[0] if after else {})}])


def get_shareable_assistants(user, scope):
    """The owner can share with any assistant of the account, and the others only with those already present."""
    assistants = Assistant.objects.filter(tenant=scope.tenant).select_related('user').prefetch_related(
        'api_keys', 'connections')
    if user_can(user, ASSISTANTS_MANAGE, scope):
        return assistants
    organization = scope.scope_organization
    condition = Q(organization=organization)
    if user_can(user, MEMBERS_MANAGE, organization):
        condition |= Q(board__organization=organization)
    elif isinstance(scope, Board):
        condition |= Q(board=scope)
    return assistants.filter(user__in=RoleAssignment.objects.filter(condition).values('user'))
