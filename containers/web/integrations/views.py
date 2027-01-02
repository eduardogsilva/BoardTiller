from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from activity.queries import add_links, get_visible_entries
from boards.models import Board
from core.actor import Actor
from core.forms import add_validation_errors
from core.pagination import paginate
from core.permissions import INTEGRATIONS_MANAGE
from core.refresh import AutoRefresh
from integrations import services
from integrations.catalog import ROUTES, BoardPermission, WebhookEvent
from integrations.forms import IntegrationForm, WebhookForm
from integrations.models import Integration
from integrations.requests import get_refused
from integrations.webhooks import send_test
from tenancy.access import require_permission

RECENT_SIZE = 10


def get_integration(request, integration_uuid):
    return Integration.objects.get_editable_or_404(request.user, uuid=integration_uuid)


def get_available_requests(integration):
    """The API requests that the permissions include, as they are documented."""
    return [(method, f'/api/v1/{route}')
            for (method, route), action in ROUTES.items() if integration.allows(action)]


@login_required
def integration_detail(request, integration_uuid):
    integration = get_integration(request, integration_uuid)
    auto_refresh = AutoRefresh(request, AutoRefresh.CONTENT)
    entries = get_visible_entries(
        request.user, integration, Q(user=integration.user) | Q(object_uuid=integration.uuid))[:RECENT_SIZE]
    grants = integration.column_grants.select_related('column')
    return auto_refresh.render('integrations/detail.html', 'integrations/includes/detail_block.html', {
        'page_title': str(integration), 'integration': integration, 'board': integration.board,
        'permissions': [label for value, label in BoardPermission.choices if value in integration.permissions],
        'grants': grants, 'creating_column': next((grant.column for grant in grants if 'create' in grant.actions), None),
        'available_requests': get_available_requests(integration),
        'events': [label for value, label in WebhookEvent.choices if value in integration.webhook_events],
        'deliveries': integration.deliveries.all()[:RECENT_SIZE],
        'entries': add_links(request.user, entries),
        'requests': integration.requests.all()[:RECENT_SIZE],
        'server_url': request.build_absolute_uri('/').rstrip('/'),
    })


@login_required
def integration_requests(request, integration_uuid):
    integration = get_integration(request, integration_uuid)
    only_refused = 'refused' in request.GET
    found = get_refused(integration) if only_refused else integration.requests.all()
    return render(request, 'integrations/requests.html', {
        'page_title': _('Requests'), 'integration': integration, 'page': paginate(request, found),
        'only_refused': only_refused,
    })


def show_secret(request, integration, secret, title, label, notice):
    """Only in this response: the value cannot be displayed again."""
    return render(request, 'integrations/secret.html', {
        'page_title': title, 'integration': integration, 'secret': secret, 'label': label, 'notice': notice})


def show_key(request, integration, full_key, title):
    return show_secret(request, integration, full_key, title, _('API key'), _(
        'Store the key on the server of the integration, never in a page or in an application that people download.'))


def show_webhook_secret(request, integration, secret):
    return show_secret(request, integration, secret, _('Signing secret'), _('Signing secret'), _(
        'Use it to verify the signature of each delivery.'))


@never_cache
@login_required
def integration_manage(request, board_uuid=None, integration_uuid=None):
    if integration_uuid:
        integration = get_integration(request, integration_uuid)
        board = integration.board
        cancel_url = reverse('integration_detail', args=[integration.uuid])
    else:
        integration = None
        board = Board.objects.get_accessible_or_404(request.user, uuid=board_uuid)
        require_permission(request.user, INTEGRATIONS_MANAGE, board)
        cancel_url = reverse('board_detail', args=[board.uuid])
    form = IntegrationForm(request.POST or None, board=board, integration=integration)
    if form.is_valid():
        try:
            saved, full_key = services.save_integration(
                Actor.from_request(request), board, integration, **form.get_values())
        except ValidationError as error:
            add_validation_errors(form, error)
        else:
            if full_key:
                return show_key(request, saved, full_key, _('Integration created'))
            messages.success(request, _('Integration saved.'))
            return redirect('integration_detail', saved.uuid)
    return render(request, 'integrations/form.html', {
        'form': form, 'board': board, 'cancel_url': cancel_url,
        'page_title': _('Edit integration') if integration else _('New integration'),
        'submit_label': _('Save') if integration else _('Create integration'),
        'delete_url': reverse('integration_delete', args=[integration.uuid]) if integration else '',
    })


def get_assignment_consequences(integration):
    cards = integration.user.assigned_cards.count()
    return [ngettext(
        'It will be unassigned from %(count)d card.', 'It will be unassigned from %(count)d cards.', cards,
    ) % {'count': cards}] if cards else []


@login_required
def integration_delete(request, integration_uuid):
    integration = get_integration(request, integration_uuid)
    board = integration.board
    if request.method == 'POST':
        services.delete_integration(Actor.from_request(request), integration)
        messages.success(request, _('Integration deleted.'))
        return redirect('board_detail', board.uuid)
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('Integration'), 'object_name': str(integration),
        'cancel_url': reverse('integration_manage', args=[integration.uuid]), 'consequences': [
            _('The key is revoked, and the request and webhook logs are deleted.'),
            *get_assignment_consequences(integration),
            _('Its cards, comments and history remain available.')],
    })


@never_cache
@login_required
def key_replace(request, integration_uuid):
    integration = get_integration(request, integration_uuid)
    if request.method == 'POST':
        saved, full_key = services.replace_key(Actor.from_request(request), integration)
        return show_key(request, saved, full_key, _('New key created'))
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('API key'), 'object_name': str(integration), 'confirm_label': _('Replace key'),
        'confirm_icon': 'ti-refresh', 'cancel_url': reverse('integration_detail', args=[integration.uuid]),
        'consequences': [_('A new key is created, and the permissions do not change.')] if integration.revoked_at else [
            _('The current key stops working immediately.'), _('The permissions do not change.')],
    })


@login_required
def key_revoke(request, integration_uuid):
    integration = get_integration(request, integration_uuid)
    detail_url = reverse('integration_detail', args=[integration.uuid])
    if request.method == 'POST':
        services.revoke_integration(Actor.from_request(request), integration)
        messages.success(request, _('API key revoked.'))
        return redirect(detail_url)
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('API key'), 'object_name': str(integration), 'cancel_url': detail_url,
        'confirm_label': _('Revoke'), 'confirm_icon': 'ti-ban', 'consequences': [
            _('The integration loses access and stops receiving events.'),
            *get_assignment_consequences(integration)],
        'warning': _('To restore access later, create a new key.'),
    })


@never_cache
@login_required
def webhook_manage(request, integration_uuid):
    integration = get_integration(request, integration_uuid)
    form = WebhookForm(request.POST or None, initial={
        'url': integration.webhook_url, 'events': integration.webhook_events})
    if form.is_valid():
        try:
            secret = services.save_webhook(
                Actor.from_request(request), integration, form.cleaned_data['url'], form.cleaned_data['events'])
        except ValidationError as error:
            add_validation_errors(form, error)
        else:
            if secret:
                return show_webhook_secret(request, integration, secret)
            messages.success(request, _('Webhook saved.') if form.cleaned_data['url'] else _('Webhook removed.'))
            return redirect('integration_detail', integration.uuid)
    return render(request, 'generic_form.html', {
        'form': form, 'page_title': _('Webhook'), 'cancel_url': reverse('integration_detail', args=[integration.uuid])})


@require_POST
@login_required
def webhook_test(request, integration_uuid):
    integration = get_integration(request, integration_uuid)
    if not integration.webhook_url or not integration.is_active:
        raise Http404
    send_test(integration)
    messages.success(request, _('Test sent. The result is displayed in the deliveries.'))
    return redirect('integration_detail', integration.uuid)


@never_cache
@login_required
def webhook_secret(request, integration_uuid):
    integration = get_integration(request, integration_uuid)
    if not integration.webhook_url:
        raise Http404
    if request.method == 'POST':
        return show_webhook_secret(
            request, integration, services.replace_webhook_secret(Actor.from_request(request), integration))
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('Signing secret'), 'object_name': str(integration), 'confirm_label': _('Replace secret'),
        'confirm_icon': 'ti-refresh', 'cancel_url': reverse('integration_detail', args=[integration.uuid]),
        'consequences': [_('New deliveries are signed with the new secret immediately.')],
    })
