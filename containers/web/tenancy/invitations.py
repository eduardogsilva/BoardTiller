"""Invitations sent by email, to create an account and optionally receive access to an organization or board."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from accounts import emails
from accounts.services import find_verified
from activity.models import ActivityEntry
from activity.services import describe_fields, record, record_account, set_fields
from boards.models import Board
from core.actor import ORIGIN_AUTOMATIC, Actor
from core.permissions import MEMBERS_MANAGE, ROLE_ORDER
from tenancy.access import require_permission
from tenancy.models import Invitation
from tenancy.services import create_account, get_members, grant_role

INVITATION_SALT = 'tenancy.invitation'
INVITATIONS_PER_DAY = 20


def get_scope_fields(scope):
    if isinstance(scope, Board):
        return {'organization': scope.organization, 'board': scope}
    return {'organization': scope, 'board': None}


def get_pending_invitations(user, scope=None):
    """Without a scope, the invitations of the user that only create an account."""
    invitations = Invitation.objects.accessible_by(user).filter(accepted_at__isnull=True)
    for name, value in get_scope_fields(scope).items():
        invitations = invitations.filter(**({name: value} if value else {f'{name}__isnull': True}))
    if scope is None:
        invitations = invitations.filter(tenant=user.tenant)
    return invitations.select_related('organization', 'board', 'invited_by')


def send_message(request, actor, invitation):
    """Counts the message in the limits and sends the link."""
    if not emails.allow_request(invitation.email, actor.ip_address):
        raise ValidationError(_('Too many messages requested. Try again later.'))
    token = signing.dumps(str(invitation.uuid), salt=INVITATION_SALT)
    emails.send_invitation(
        invitation, find_verified(invitation.email), request.build_absolute_uri(reverse('invitation', args=[token])))


def check_daily_limit(user):
    """Counted in the activity log, so canceled invitations also count."""
    get_user_model().objects.select_for_update().get(uuid=user.uuid)
    sent = ActivityEntry.objects.filter(
        user=user, object_type='invitation', action__in=['invited', 'resent'],
        created__gt=timezone.now() - timedelta(days=1)).count()
    if sent >= INVITATIONS_PER_DAY:
        raise ValidationError(_('Daily limit of invitations reached. Try again tomorrow.'))


@transaction.atomic
def send_invitation(request, actor, scope, address, role=''):
    """Invites an address, or sends again the invitation it already has."""
    if scope:
        require_permission(actor.user, MEMBERS_MANAGE, scope)
    check_daily_limit(actor.user)
    address = address.lower()
    pending = get_pending_invitations(actor.user, scope).filter(email=address).first()
    if pending:
        return resend_invitation(request, actor, pending, role)
    invitation = Invitation.objects.create(
        tenant=scope.tenant if scope else actor.user.tenant, email=address, role=role, invited_by=actor.user,
        sent_at=timezone.now(), **get_scope_fields(scope))
    record(actor, 'invited', invitation, MEMBERS_MANAGE, describe_fields(invitation, ['role'], 'after'))
    send_message(request, actor, invitation)
    return invitation


@transaction.atomic
def resend_invitation(request, actor, invitation, role=''):
    """Renews the validity. Who sends it again becomes the sender."""
    require_permission(actor.user, MEMBERS_MANAGE, invitation)
    check_daily_limit(actor.user)
    changes = set_fields(invitation, {'role': role or invitation.role})
    invitation.invited_by = actor.user
    invitation.sent_at = timezone.now()
    invitation.save()
    record(actor, 'resent', invitation, MEMBERS_MANAGE, changes)
    send_message(request, actor, invitation)
    return invitation


@transaction.atomic
def cancel_invitation(actor, invitation):
    require_permission(actor.user, MEMBERS_MANAGE, invitation)
    record(actor, 'canceled', invitation, MEMBERS_MANAGE, describe_fields(invitation, ['role'], 'before'))
    invitation.delete()


def read_invitation(token):
    """The invitation of a link, or None if it was used, canceled, expired or its sender lost the permission."""
    try:
        invitation_uuid = signing.loads(token, salt=INVITATION_SALT)
    except signing.BadSignature:
        return None
    invitation = Invitation.objects.filter(uuid=invitation_uuid, accepted_at__isnull=True).first()
    return invitation if invitation and invitation.is_valid else None


def has_role(user, scope, role):
    """Whether the user already has this role or a higher one."""
    member = next((member for member in get_members(scope) if member['user'] == user), None)
    if member is None:
        return False
    return bool(member.get('is_owner')) or ROLE_ORDER.index(member['role']) >= ROLE_ORDER.index(role)


@transaction.atomic
def accept_invitation(actor, invitation):
    """Gives the access on behalf of the sender. It never lowers a role the person already has."""
    invitation = Invitation.objects.select_for_update().filter(
        uuid=invitation.uuid, accepted_at__isnull=True).first()
    if invitation is None or not invitation.is_valid:
        raise ValidationError(_('This invitation is no longer valid.'))
    invitation.accepted_at = timezone.now()
    invitation.save()
    record(actor, 'accepted', invitation, MEMBERS_MANAGE)
    if invitation.scope and not has_role(actor.user, invitation.scope, invitation.role):
        sender = Actor(invitation.invited_by, origin=ORIGIN_AUTOMATIC)
        grant_role(sender, invitation.scope, actor.user, invitation.role)


@transaction.atomic
def create_invited_account(form, ip_address, invitation):
    """The address is already verified, because the link was sent to it."""
    user = form.save(commit=False)
    user.email = invitation.email
    user.email_verified_at = timezone.now()
    user.save()
    actor = Actor(user, ip_address=ip_address)
    create_account(actor, user)
    record_account(actor, 'email_verified', user)
    accept_invitation(actor, invitation)
    return user
