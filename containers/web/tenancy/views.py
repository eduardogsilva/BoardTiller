from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.http import require_POST

from accounts.forms import InvitedSignUpForm
from accounts.protection import check_form, get_refused_values, get_status
from accounts.services import find_verified
from assistants.models import Assistant
from boards.finding import get_highlights
from boards.models import Board, BoardPreference, Card
from core.actor import Actor
from core.forms import add_validation_errors
from core.http import redirect_page
from core.permissions import (
    ACTIVITY_VIEW, ASSISTANTS_MANAGE, BOARDS_CREATE, INTEGRATIONS_MANAGE, MEMBERS_MANAGE, ORGANIZATIONS_MANAGE,
    ORGANIZATIONS_TRANSFER, RoleChoices,
)
from core.refresh import AutoRefresh
from integrations.models import Integration
from tenancy import invitations as invitation_services
from tenancy import transfers
from tenancy.access import require_permission, user_can
from tenancy.forms import InvitationForm, OrganizationForm, ShareAssistantForm, ShareForm, TransferForm
from tenancy.models import Invitation, Organization, OwnershipTransfer, RoleAssignment
from tenancy.services import delete_organization, get_members, grant_role, revoke_role, save_organization

SCOPES = {'organization': Organization, 'board': Board}


@login_required
def home(request):
    organizations = Organization.objects.accessible_by(request.user).select_related('tenant__owner')
    boards = Board.objects.accessible_by(request.user).select_related('organization__tenant__owner', 'background')
    auto_refresh = AutoRefresh(request, AutoRefresh.UPDATED, querysets=[
        organizations, boards, RoleAssignment.objects.filter(user=request.user),
        transfers.get_received_transfers(request.user), BoardPreference.objects.filter(user=request.user),
    ])
    creatable = set(Organization.objects.allowing(request.user, BOARDS_CREATE).values_list('uuid', flat=True))
    groups = {
        organization.uuid: {
            'organization': organization, 'boards': [], 'can_open': True, 'can_create': organization.uuid in creatable,
            'is_own': organization.tenant.owner == request.user,
        } for organization in organizations
    }
    for board in boards:
        group = groups.setdefault(board.organization.uuid, {
            'organization': board.organization, 'boards': [], 'can_open': False, 'can_create': False, 'is_own': False,
        })
        group['boards'].append(board)
    favorites, recent_boards = get_highlights(request.user, boards)
    return auto_refresh.render('tenancy/home.html', 'tenancy/includes/home_block.html', {
        'favorites': favorites, 'recent_boards': recent_boards,
        'page_title': _('Boards'), 'transfers': transfers.get_received_transfers(request.user),
        'own_groups': [group for group in groups.values() if group['is_own']],
        'shared_groups': [group for group in groups.values() if not group['is_own']],
    })


@login_required
def organization_detail(request, organization_uuid):
    organization = Organization.objects.get_accessible_or_404(request.user, uuid=organization_uuid)
    boards = Board.objects.accessible_by(request.user).filter(organization=organization).select_related('background')
    found = get_members(organization)
    auto_refresh = AutoRefresh(request, AutoRefresh.UPDATED, querysets=[
        Organization.objects.accessible_by(request.user).filter(uuid=organization.uuid), boards,
        RoleAssignment.objects.filter(organization=organization),
    ])
    return auto_refresh.render('tenancy/organization.html', 'tenancy/includes/organization_block.html', {
        'page_title': organization.name, 'organization': organization, 'boards': boards,
        'people': [member for member in found if not member['user'].is_assistant],
        'assistants': [member for member in found if member['user'].is_assistant],
        'can_manage': user_can(request.user, ORGANIZATIONS_MANAGE, organization),
        'can_share': user_can(request.user, MEMBERS_MANAGE, organization),
        'can_transfer': user_can(request.user, ORGANIZATIONS_TRANSFER, organization),
        'can_create': user_can(request.user, BOARDS_CREATE, organization),
        'can_manage_assistants': user_can(request.user, ASSISTANTS_MANAGE, organization),
        'can_view_activity': user_can(request.user, ACTIVITY_VIEW, organization),
    })


@login_required
def organization_manage(request, organization_uuid=None):
    organization = None
    if organization_uuid:
        organization = Organization.objects.get_editable_or_404(request.user, uuid=organization_uuid)
    form = OrganizationForm(request.POST or None, instance=organization)
    if form.is_valid():
        if organization:
            # The form already changed the object, and the service compares it with the saved values.
            organization.refresh_from_db()
        try:
            saved = save_organization(Actor.from_request(request), organization, form.cleaned_data['name'])
        except ValidationError as error:
            add_validation_errors(form, error)
        else:
            messages.success(request, _('Organization saved.'))
            return redirect_page(request, 'organization_detail', saved.uuid)
    return render(request, 'generic_form.html', {
        'closes_dialog': True, 'focus_first': organization is None, 'form': form, 'page_title': _('Edit organization') if organization else _('New organization'),
        'cancel_url': reverse('organization_detail', args=[organization.uuid]) if organization else reverse('home'),
        'delete_url': reverse('organization_delete', args=[organization.uuid]) if organization else '',
    })


@login_required
def organization_delete(request, organization_uuid):
    organization = Organization.objects.get_editable_or_404(request.user, uuid=organization_uuid)
    if request.method == 'POST':
        try:
            delete_organization(Actor.from_request(request), organization)
        except ValidationError as error:
            messages.error(request, error.messages[0])
            return redirect('organization_detail', organization.uuid)
        messages.success(request, _('Organization deleted.'))
        return redirect('home')
    boards = organization.boards.count()
    cards = Card.objects.filter(column__board__organization=organization).count()
    assistants = Assistant.objects.filter(user__in=RoleAssignment.objects.filter(
        Q(organization=organization) | Q(board__organization=organization)).values('user')).count()
    consequences = []
    if boards:
        consequences.append(ngettext('%(count)d board will be deleted.', '%(count)d boards will be deleted.', boards)
                            % {'count': boards})
    if cards:
        consequences.append(ngettext('%(count)d card will be deleted.', '%(count)d cards will be deleted.', cards)
                            % {'count': cards})
    if assistants:
        consequences.append(ngettext(
            '%(count)d assistant will lose access.',
            '%(count)d assistants will lose access.', assistants) % {'count': assistants})
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('Organization'), 'object_name': organization.name, 'consequences': consequences,
        'cancel_url': reverse('organization_manage', args=[organization.uuid]),
    })


@login_required
def organization_transfer(request, organization_uuid):
    """Asks another person to become the owner, or shows the request that was not answered yet."""
    organization = Organization.objects.get_accessible_or_404(request.user, uuid=organization_uuid)
    require_permission(request.user, ORGANIZATIONS_TRANSFER, organization)
    form = TransferForm(request.POST or None)
    if form.is_valid():
        try:
            transfers.request_transfer(
                request, Actor.from_request(request), organization, form.cleaned_data['user'])
        except ValidationError as error:
            add_validation_errors(form, error)
        else:
            messages.success(request, _('Transfer requested.'))
            return redirect('organization_transfer', organization.uuid)
    return render(request, 'tenancy/transfer.html', {
        'form': form, 'organization': organization, 'page_title': _('Transfer organization'),
        'transfer': transfers.get_valid_transfers().filter(organization=organization).first()})


@require_POST
@login_required
def transfer_cancel(request, organization_uuid):
    transfer = get_object_or_404(
        OwnershipTransfer.objects.accessible_by(request.user), organization__uuid=organization_uuid)
    transfers.cancel_transfer(Actor.from_request(request), transfer)
    messages.success(request, _('Transfer canceled.'))
    return redirect_page(request, 'organization_detail', organization_uuid)


@login_required
def transfer_answer(request, transfer_uuid):
    """The page of the person who receives the organization."""
    transfer = get_object_or_404(transfers.get_received_transfers(request.user), uuid=transfer_uuid)
    organization = transfer.organization
    answer = request.POST.get('answer')
    if answer in ('accept', 'decline'):
        actor = Actor.from_request(request)
        if answer == 'decline':
            transfers.decline_transfer(actor, transfer)
            messages.success(request, _('Transfer declined.'))
            return redirect_page(request, 'home')
        try:
            transfers.accept_transfer(actor, transfer)
        except ValidationError as error:
            messages.error(request, error.messages[0])
            return redirect_page(request, 'transfer_answer', transfer.uuid)
        messages.success(request, _('You are now the owner of this organization.'))
        return redirect_page(request, 'organization_detail', organization.uuid)
    return render(request, 'tenancy/transfer_answer.html', {
        'transfer': transfer, 'organization': organization, 'page_title': _('Organization transfer'),
        'boards': organization.boards.count(), 'people': transfers.count_people(organization)})


def get_scope(request, scope_type, scope_uuid):
    if scope_type not in SCOPES:
        raise Http404
    scope = SCOPES[scope_type].objects.get_accessible_or_404(request.user, uuid=scope_uuid)
    require_permission(request.user, MEMBERS_MANAGE, scope)
    return scope


def redirect_to_members(scope_type, scope):
    return redirect('members', scope_type, scope.uuid)


@login_required
def members(request, scope_type, scope_uuid):
    scope = get_scope(request, scope_type, scope_uuid)
    # The page has one form for people and another for assistants.
    is_assistant = 'assistant' in request.POST
    form = ShareForm(None if is_assistant else request.POST or None)
    assistant_form = ShareAssistantForm(request.POST if is_assistant else None, user=request.user, scope=scope)
    sent_form = assistant_form if is_assistant else form
    if sent_form.is_valid():
        try:
            assignment = grant_role(
                Actor.from_request(request), scope, sent_form.cleaned_data['user'], sent_form.cleaned_data['role'])
        except ValidationError as error:
            add_validation_errors(sent_form, error)
        else:
            messages.success(request, _('%(name)s now has the %(role)s role.') % {
                'name': assignment.user, 'role': assignment.get_role_display()})
            return redirect_to_members(scope_type, scope)
    return render_members(request, scope_type, scope, form=form, assistant_form=assistant_form)


def render_members(request, scope_type, scope, **forms):
    found = get_members(scope)
    return render(request, 'tenancy/members.html', {
        'form': ShareForm(), 'assistant_form': ShareAssistantForm(user=request.user, scope=scope),
        'invitation_form': InvitationForm(scope=scope), **forms,
        'invitations': invitation_services.get_pending_invitations(request.user, scope),
        'scope': scope, 'scope_type': scope_type, 'roles': RoleChoices,
        'people': [member for member in found if member['user'].is_person],
        'assistants': [member for member in found if member['user'].is_assistant],
        'can_manage_integrations': scope_type == 'board' and user_can(request.user, INTEGRATIONS_MANAGE, scope),
        'integrations': Integration.objects.accessible_by(request.user).filter(
            board=scope).select_related('user') if scope_type == 'board' else [],
        'can_manage_assistants': user_can(request.user, ASSISTANTS_MANAGE, scope),
        'page_title': _('Share %(name)s') % {'name': scope},
        'back_url': reverse('board_detail' if scope_type == 'board' else 'organization_detail', args=[scope.uuid]),
    })


def require_emails():
    if not settings.EMAILS_ENABLED:
        raise Http404


def send_from_form(request, form, scope=None):
    """Returns whether the invitation was sent. Errors are added to the form."""
    if not form.is_valid():
        return False
    try:
        sent = invitation_services.send_invitation(
            request, Actor.from_request(request), scope, form.cleaned_data['email'], form.cleaned_data.get('role', ''))
    except ValidationError as error:
        add_validation_errors(form, error)
        return False
    messages.success(request, _('Invitation sent to %(address)s.') % {'address': sent.email})
    return True


@require_POST
@login_required
def member_invite(request, scope_type, scope_uuid):
    require_emails()
    scope = get_scope(request, scope_type, scope_uuid)
    form = InvitationForm(request.POST, scope=scope)
    if send_from_form(request, form, scope):
        return redirect_to_members(scope_type, scope)
    return render_members(request, scope_type, scope, invitation_form=form)


@login_required
def invitations(request):
    """Invitations that only create an account, without access to any board."""
    require_emails()
    form = InvitationForm(request.POST or None)
    if send_from_form(request, form):
        return redirect('invitations')
    return render(request, 'tenancy/invitations.html', {
        'invitation_form': form, 'invitations': invitation_services.get_pending_invitations(request.user),
        'invite_url': reverse('invitations'), 'page_title': _('Invite someone'), 'back_url': reverse('home'),
    })


def get_pending_invitation(request, invitation_uuid):
    return Invitation.objects.get_editable_or_404(request.user, uuid=invitation_uuid, accepted_at__isnull=True)


def redirect_to_invitations(found):
    if found.scope is None:
        return redirect('invitations')
    return redirect_to_members('board' if found.board else 'organization', found.scope)


@require_POST
@login_required
def invitation_resend(request, invitation_uuid):
    require_emails()
    found = get_pending_invitation(request, invitation_uuid)
    try:
        invitation_services.resend_invitation(request, Actor.from_request(request), found)
        messages.success(request, _('Invitation sent to %(address)s.') % {'address': found.email})
    except ValidationError as error:
        messages.error(request, error.messages[0])
    return redirect_to_invitations(found)


@require_POST
@login_required
def invitation_cancel(request, invitation_uuid):
    found = get_pending_invitation(request, invitation_uuid)
    invitation_services.cancel_invitation(Actor.from_request(request), found)
    messages.success(request, _('Invitation canceled.'))
    return redirect_to_invitations(found)


def invitation(request, token):
    """Accepts an invitation, with the account of the person or with a new one."""
    found = invitation_services.read_invitation(token)
    context = {'invitation': found, 'page_title': _('Invitation')}
    if found is None:
        return render(request, 'tenancy/invitation.html', context)
    place = reverse('home')
    if found.scope:
        place = reverse('board_detail' if found.board else 'organization_detail', args=[found.scope.uuid])
    if request.user.is_authenticated:
        if request.method == 'POST' and found.scope:
            try:
                invitation_services.accept_invitation(Actor.from_request(request), found)
            except ValidationError as error:
                messages.error(request, error.messages[0])
                return redirect('home')
            messages.success(request, _('Invitation accepted.'))
            return redirect(place)
        return render(request, 'tenancy/invitation.html', context)
    if find_verified(found.email):
        return render(request, 'tenancy/invitation.html', {**context, 'has_account': True})
    refusal = check_form(request, 'invitation')
    form = InvitedSignUpForm(
        None if refusal else request.POST or None, address=found.email, initial=get_refused_values(request))
    if form.is_valid():
        try:
            user = invitation_services.create_invited_account(form, Actor.from_request(request).ip_address, found)
        except ValidationError as error:
            add_validation_errors(form, error)
        else:
            login(request, user)
            messages.success(request, _('Welcome to BoardTiller.'))
            return redirect(place)
    return render(request, 'tenancy/invitation.html', {**context, 'form': form}, status=get_status(request))


def get_assignment(scope_type, scope, assignment_uuid):
    return get_object_or_404(RoleAssignment.objects.filter(**{scope_type: scope}), uuid=assignment_uuid)


@require_POST
@login_required
def member_role(request, scope_type, scope_uuid, assignment_uuid):
    scope = get_scope(request, scope_type, scope_uuid)
    assignment = get_assignment(scope_type, scope, assignment_uuid)
    role = request.POST.get('role')
    if role not in RoleChoices.values:
        raise Http404
    try:
        grant_role(Actor.from_request(request), scope, assignment.user, role)
        messages.success(request, _('Role updated.'))
    except ValidationError as error:
        messages.error(request, error.messages[0])
    return redirect_to_members(scope_type, scope)


@require_POST
@login_required
def member_remove(request, scope_type, scope_uuid, assignment_uuid):
    scope = get_scope(request, scope_type, scope_uuid)
    assignment = get_assignment(scope_type, scope, assignment_uuid)
    is_self = assignment.user == request.user
    revoke_role(Actor.from_request(request), scope, assignment)
    messages.success(request, _('Access removed.'))
    return redirect_page(request, 'home') if is_self else redirect_to_members(scope_type, scope)


@login_required
def leave(request, scope_type, scope_uuid):
    """Lets a person give up a shared organization or board."""
    if scope_type not in SCOPES:
        raise Http404
    scope = SCOPES[scope_type].objects.get_accessible_or_404(request.user, uuid=scope_uuid)
    assignment = get_object_or_404(RoleAssignment.objects.filter(**{scope_type: scope}), user=request.user)
    if request.method == 'POST':
        revoke_role(Actor.from_request(request), scope, assignment)
        messages.success(request, _('You left %(name)s.') % {'name': scope})
        return redirect_page(request, 'home')
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('Board') if scope_type == 'board' else _('Organization'), 'object_name': str(scope),
        'cancel_url': reverse('home'), 'closes_dialog': True, 'confirm_label': _('Leave'), 'confirm_icon': 'ti-logout',
        'warning': _('You will lose access until someone shares it with you again.'),
    })
