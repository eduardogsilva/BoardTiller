from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.cache import never_cache

from assistants.forms import ApiKeyForm, AssistantForm
from assistants.models import ApiKey, Assistant
from assistants.services import create_api_key, delete_assistant, revoke_api_key, save_assistant
from assistants.work import get_period, summarize
from core.actor import Actor
from mcp.services import get_connections
from tenancy.models import Organization


@login_required
def assistant_list(request):
    assistants = Assistant.objects.accessible_by(request.user).select_related('user').prefetch_related(
        'api_keys', 'connections', 'user__role_assignments__organization', 'user__role_assignments__board__organization')
    for assistant in assistants:
        assignments = assistant.user.role_assignments.all()
        assistant.place_names = sorted({str(assignment.scope_organization) for assignment in assignments})
    return render(request, 'assistants/list.html', {
        'mcp_url': request.build_absolute_uri(reverse('mcp')),
        'page_title': _('AI assistants'), 'assistants': assistants,
        'base_url': request.build_absolute_uri('/api/v1'),
    })


@login_required
def assistant_detail(request, assistant_uuid):
    assistant = Assistant.objects.get_accessible_or_404(request.user, uuid=assistant_uuid)
    groups = {
        organization: {'organization': organization, 'assignment': None, 'board_assignments': []}
        for organization in Organization.objects.filter(tenant=assistant.tenant)
    }
    for assignment in assistant.user.role_assignments.select_related('organization', 'board__organization'):
        group = groups[assignment.scope_organization]
        if assignment.board:
            group['board_assignments'].append(assignment)
        else:
            group['assignment'] = assignment
    return render(request, 'assistants/detail.html', {
        'page_title': str(assistant), 'assistant': assistant, 'api_keys': assistant.api_keys.all(),
        'connections': get_connections(assistant),
        'groups': groups.values(),
    })


@login_required
def assistant_work(request, assistant_uuid):
    """What the assistant did since the last review or in a period."""
    assistant = Assistant.objects.get_accessible_or_404(request.user, uuid=assistant_uuid)
    if request.method == 'POST':
        # The moment when the page was opened: later changes stay for the next review.
        seen_at = parse_datetime(request.POST.get('seen_at', ''))
        if seen_at is None or timezone.is_naive(seen_at):
            raise Http404
        Assistant.objects.filter(uuid=assistant.uuid).update(reviewed_at=min(seen_at, timezone.now()))
        messages.success(request, _('Work marked as reviewed.'))
        return redirect('assistant_work', assistant.uuid)
    opened_at = timezone.now()
    period, since = get_period(assistant, request.GET.get('days'))
    return render(request, 'assistants/work.html', {
        'page_title': _('Work summary'), 'assistant': assistant, 'period': period, 'since': since,
        'opened_at': opened_at.isoformat(), 'periods': [
            *([('review', _('Since the last review'))] if assistant.reviewed_at else []),
            ('1', _('Last 24 hours')), ('7', _('Last 7 days')), ('30', _('Last 30 days'))],
        **summarize(request.user, assistant, since),
    })


@login_required
def assistant_manage(request, assistant_uuid=None):
    if assistant_uuid:
        assistant = Assistant.objects.get_editable_or_404(request.user, uuid=assistant_uuid)
        initial = {'name': assistant.user.name, 'color': assistant.user.color, 'description': assistant.description}
        cancel_url = reverse('assistant_detail', args=[assistant.uuid])
    else:
        assistant = None
        initial = {}
        cancel_url = reverse('assistant_list')
    form = AssistantForm(request.POST or None, initial=initial)
    if form.is_valid():
        saved = save_assistant(Actor.from_request(request), assistant, **form.cleaned_data)
        messages.success(request, _('Assistant saved.') if assistant else _(
            'Assistant created. Create an API key and share organizations or boards with it.'))
        return redirect('assistant_detail', saved.uuid)
    return render(request, 'generic_form.html', {
        'form': form, 'page_title': _('Edit assistant') if assistant else _('New assistant'),
        'cancel_url': cancel_url,
        'delete_url': reverse('assistant_delete', args=[assistant.uuid]) if assistant else '',
        'help_template': 'assistants/help/assistant.html',
    })


@login_required
def assistant_delete(request, assistant_uuid):
    assistant = Assistant.objects.get_editable_or_404(request.user, uuid=assistant_uuid)
    if request.method == 'POST':
        delete_assistant(Actor.from_request(request), assistant)
        messages.success(request, _('Assistant deleted.'))
        return redirect('assistant_list')
    keys = sum(api_key.is_active for api_key in assistant.api_keys.all())
    connections = sum(connection.is_active for connection in get_connections(assistant))
    cards = assistant.user.assigned_cards.count()
    consequences = [_('Its comments and history remain available.')]
    if keys:
        consequences.insert(0, ngettext(
            '%(count)d API key will be revoked.', '%(count)d API keys will be revoked.', keys) % {'count': keys})
    if connections:
        consequences.insert(0, ngettext(
            '%(count)d application will be disconnected.', '%(count)d applications will be disconnected.', connections,
        ) % {'count': connections})
    if cards:
        consequences.insert(0, ngettext(
            'It will be unassigned from %(count)d card.', 'It will be unassigned from %(count)d cards.', cards,
        ) % {'count': cards})
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('Assistant'), 'object_name': str(assistant), 'consequences': consequences,
        'cancel_url': reverse('assistant_manage', args=[assistant.uuid]),
    })


@never_cache
@login_required
def api_key_manage(request, assistant_uuid):
    assistant = Assistant.objects.get_editable_or_404(request.user, uuid=assistant_uuid)
    form = ApiKeyForm(request.POST or None)
    if form.is_valid():
        api_key, full_key = create_api_key(Actor.from_request(request), assistant, **form.cleaned_data)
        # Shown in this response only: the full key is not stored anywhere.
        return render(request, 'assistants/key_created.html', {
            'page_title': _('API key created'), 'assistant': assistant, 'api_key': api_key, 'full_key': full_key,
        })
    return render(request, 'generic_form.html', {
        'form': form, 'page_title': _('New API key'), 'submit_label': _('Create key'),
        'cancel_url': reverse('assistant_detail', args=[assistant.uuid]),
    })


@login_required
def api_key_revoke(request, api_key_uuid):
    api_key = ApiKey.objects.get_editable_or_404(request.user, uuid=api_key_uuid)
    detail_url = reverse('assistant_detail', args=[api_key.assistant.uuid])
    if request.method == 'POST':
        revoke_api_key(Actor.from_request(request), api_key)
        messages.success(request, _('API key revoked.'))
        return redirect(detail_url)
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('API key'), 'object_name': api_key.name, 'cancel_url': detail_url,
        'confirm_label': _('Revoke'), 'confirm_icon': 'ti-ban',
        'consequences': [_('%(name)s loses API access through this key.') % {'name': api_key.assistant}],
    })
