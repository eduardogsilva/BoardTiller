"""Moves an organization, with its boards, files and history, to the account of another person who accepts it.

It is the only operation that changes the tenant of existing records.
"""

from datetime import timedelta
from uuid import uuid4

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.http import Http404
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.utils.translation import gettext_noop

from accounts import emails
from activity.models import ActivityEntry
from activity.services import describe_fields, record
from boards.attachments import get_used_space, move_to_account, remove_files
from boards.models import Attachment, Board
from core.permissions import MEMBERS_MANAGE, ORGANIZATIONS_MANAGE, ORGANIZATIONS_TRANSFER
from integrations.services import revoke_for_transfer
from tenancy.access import TenantModel, require_permission
from tenancy.models import TRANSFER_DAYS, Organization, OwnershipTransfer, RoleAssignment, Tenant
from tenancy.services import DEFAULT_ORGANIZATION_NAME, remove_lost_assignees


def get_valid_transfers():
    return OwnershipTransfer.objects.filter(
        sent_at__gt=timezone.now() - timedelta(days=TRANSFER_DAYS)).select_related(
        'organization__tenant__owner', 'recipient')


def get_received_transfers(user):
    """The recipient does not have access to the organization yet, so this does not depend on roles."""
    return get_valid_transfers().filter(recipient=user)


def get_roles(organization):
    return RoleAssignment.objects.filter(Q(organization=organization) | Q(board__organization=organization))


def count_people(organization):
    """Other people who keep their access."""
    return get_roles(organization).filter(
        user__assistant=None).exclude(user=organization.transfer.recipient).values('user').distinct().count()


def describe_owner(previous, new):
    return [{'field': 'owner', 'label': gettext_noop('owner').capitalize(), 'before': str(previous), 'after': str(new)}]


@transaction.atomic
def request_transfer(request, actor, organization, recipient):
    """Replaces a previous request that expired."""
    require_permission(actor.user, ORGANIZATIONS_TRANSFER, organization)
    if recipient == organization.tenant.owner:
        raise ValidationError({'username': _('This person is already the owner.')})
    Organization.objects.select_for_update().get(uuid=organization.uuid)
    if get_valid_transfers().filter(organization=organization).exists():
        raise ValidationError(_('There is already a pending transfer. Cancel it first.'))
    OwnershipTransfer.objects.filter(organization=organization).delete()
    transfer = OwnershipTransfer.objects.create(
        tenant=organization.tenant, organization=organization, recipient=recipient)
    record(actor, 'transfer_requested', organization, ORGANIZATIONS_TRANSFER, describe_owner(actor.user, recipient))
    if settings.EMAILS_ENABLED and recipient.email_verified_at:
        if not emails.allow_request(recipient.email, actor.ip_address):
            raise ValidationError(_('Too many messages requested. Try again later.'))
        emails.send_transfer(
            transfer, actor.user, request.build_absolute_uri(reverse('transfer_answer', args=[transfer.uuid])))
    return transfer


@transaction.atomic
def cancel_transfer(actor, transfer):
    require_permission(actor.user, ORGANIZATIONS_TRANSFER, transfer)
    record(actor, 'transfer_canceled', transfer.organization, ORGANIZATIONS_TRANSFER)
    transfer.delete()


@transaction.atomic
def decline_transfer(actor, transfer):
    transfer = lock_transfer(actor, transfer)
    record(actor, 'transfer_declined', transfer.organization, ORGANIZATIONS_TRANSFER)
    transfer.delete()


def lock_transfer(actor, transfer):
    """Reads the request again, because the other person may have canceled it."""
    transfer = get_received_transfers(actor.user).select_for_update(of=['self']).filter(uuid=transfer.uuid).first()
    if transfer is None:
        raise Http404
    return transfer


def accept_transfer(actor, transfer):
    created = []
    try:
        with transaction.atomic():
            return move_organization(actor, transfer, created)
    except BaseException:
        # The database returned to the previous state, which uses the original files.
        remove_files(created)
        raise


def move_organization(actor, transfer, created):
    transfer = lock_transfer(actor, transfer)
    new = actor.user.tenant
    uuids = [transfer.tenant.uuid, new.uuid]
    list(Tenant.objects.select_for_update().filter(uuid__in=uuids).order_by('pk'))
    organization = Organization.objects.select_for_update().get(uuid=transfer.organization.uuid)
    boards = list(Board.objects.select_for_update().filter(organization=organization))
    previous = organization.tenant
    attachments = Attachment.objects.filter(card__column__board__organization=organization)
    size = attachments.aggregate(total=Sum('size'))['total'] or 0
    if settings.ATTACHMENTS_ACCOUNT_BYTES and get_used_space(new) + size > settings.ATTACHMENTS_ACCOUNT_BYTES:
        raise ValidationError(_('There is not enough attachment space in your account.'))
    transfer.delete()
    created += move_to_account(attachments, new)
    # The assistants belong to the previous account, and the new owner no longer needs a role.
    removed = get_roles(organization).filter(Q(user__assistant__isnull=False) | Q(user=actor.user))
    lost = {assignment.user for assignment in removed.select_related('user') if assignment.user != actor.user}
    lost.add(previous.owner)
    for assignment in removed.filter(user__assistant__isnull=False).select_related('user', 'organization', 'board'):
        record(actor, 'unshared', assignment, MEMBERS_MANAGE, describe_fields(assignment, ['role'], 'before'))
    removed.delete()
    revoke_for_transfer(actor, organization)
    name = get_free_name(new, organization.name, previous.owner)
    change_tenant(organization, boards, new)
    Organization.objects.filter(uuid=organization.uuid).update(tenant=new, name=name, updated=timezone.now())
    organization = Organization.objects.get(uuid=organization.uuid)
    remove_lost_assignees(actor, list(Board.objects.filter(organization=organization)), lost)
    entry = record(
        actor, 'transferred', organization, ORGANIZATIONS_TRANSFER, describe_owner(previous.owner, actor.user))
    record_in_previous_account(actor, entry, previous)
    return organization


def get_free_name(tenant, name, previous_owner):
    """The names are unique in each account, and every account starts with the same one."""
    names = set(Organization.objects.filter(tenant=tenant).values_list('name', flat=True))
    if name not in names:
        return name
    suffix = f' ({previous_owner})'
    candidate, number = name[:100 - len(suffix)] + suffix, 2
    while candidate in names:
        suffix = f' ({number})'
        candidate, number = name[:100 - len(suffix)] + suffix, number + 1
    return candidate


def change_tenant(organization, boards, tenant):
    """Every model that belongs to an organization or board defines its path to it."""
    for model in apps.get_models():
        if not issubclass(model, TenantModel) or model in (Organization, ActivityEntry):
            continue
        condition = Q()
        if model.organization_path:
            condition |= Q(**{model.organization_path: organization})
        if model.board_path and model.board_path != 'pk':
            condition |= Q(**{f'{model.board_path}__organization': organization})
        if condition:
            model.objects.filter(condition).update(tenant=tenant, updated=timezone.now())
    # The history of a board that was moved to another organization stays with that board.
    uuids = [board.uuid for board in boards]
    others = Board.objects.exclude(organization=organization).filter(tenant=organization.tenant).values('uuid')
    ActivityEntry.objects.filter(
        Q(board_uuid__in=uuids) | Q(organization=organization) & (
            Q(board_uuid=None) | ~Q(board_uuid__in=others))).update(tenant=tenant)
    # The entries that stay must not point to an organization of another account.
    ActivityEntry.objects.filter(organization=organization).exclude(tenant=tenant).update(organization=None)
    ActivityEntry.objects.filter(board_uuid__in=uuids).exclude(organization=organization).update(
        organization=organization)


def record_in_previous_account(actor, entry, tenant):
    """The previous owner also keeps a record of the transfer, and always has at least one organization."""
    entry.pk, entry.uuid, entry._state.adding = None, uuid4(), True
    entry.tenant, entry.organization, entry.ip_address = tenant, None, None
    entry.save()
    if not Organization.objects.filter(tenant=tenant).exists():
        organization = Organization.objects.create(tenant=tenant, name=DEFAULT_ORGANIZATION_NAME)
        record(actor, 'created', organization, ORGANIZATIONS_MANAGE, describe_fields(organization, ['name'], 'after'))
