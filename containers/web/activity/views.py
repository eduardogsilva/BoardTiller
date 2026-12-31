from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext as _

from activity.forms import ActivityFilterForm
from activity.models import ActivityEntry
from assistants.models import Assistant
from boards.models import Board, Card
from core.pagination import paginate
from core.permissions import ACTIVITY_VIEW, ASSISTANTS_MANAGE, MEMBERS_MANAGE
from tenancy.access import require_permission, user_can
from tenancy.models import Organization

HISTORY_MODELS = {'board': Board, 'card': Card, 'organization': Organization, 'assistant': Assistant}
RESTRICTED_PERMISSIONS = [MEMBERS_MANAGE, ASSISTANTS_MANAGE]


@login_required
def activity_log(request):
    entries = ActivityEntry.objects.accessible_by(request.user).select_related('user', 'organization')
    form = ActivityFilterForm(request.GET or None)
    if form.is_valid():
        filters = form.cleaned_data
        if filters['q']:
            entries = entries.filter(
                Q(user_name__icontains=filters['q']) | Q(object_name__icontains=filters['q'])
                | Q(parent_name__icontains=filters['q']) | Q(board_name__icontains=filters['q']))
        if filters['action']:
            entries = entries.filter(action=filters['action'])
        if filters['area']:
            entries = entries.filter(object_type=filters['area'])
        if filters['origin']:
            entries = entries.filter(origin=filters['origin'])
        if filters['date_from']:
            entries = entries.filter(created__date__gte=filters['date_from'])
        if filters['date_to']:
            entries = entries.filter(created__date__lte=filters['date_to'])
    return render(request, 'activity/log.html', {
        'page_title': _('Activity'), 'form': form, 'page': paginate(request, entries),
        'is_filtered': any(request.GET.get(name) for name in form.fields),
    })


@login_required
def history(request, object_type, object_uuid):
    """Changes of one object and its parts, visible to anyone who can see the object."""
    if object_type not in HISTORY_MODELS:
        raise Http404
    target = HISTORY_MODELS[object_type].objects.get_accessible_or_404(request.user, uuid=object_uuid)
    if object_type == 'board':
        condition = Q(board_uuid=target.uuid)
    elif object_type == 'assistant':
        condition = Q(user=target.user, organization=target.organization) | Q(object_uuid=target.uuid) | Q(
            parent_uuid=target.uuid)
    elif object_type == 'organization':
        require_permission(request.user, ACTIVITY_VIEW, target)
        condition = Q(organization=target)
    else:
        condition = Q(object_uuid=target.uuid) | Q(parent_uuid=target.uuid)
    entries = ActivityEntry.objects.filter(condition, tenant=target.tenant).select_related('user', 'organization')
    if not user_can(request.user, MEMBERS_MANAGE, target):
        entries = entries.exclude(permission__in=RESTRICTED_PERMISSIONS)
    fields = {
        change['field']: change['label'] for changes in entries.values_list('changes', flat=True) for change in changes
    }
    field = request.GET.get('field', '')
    if field:
        entries = entries.filter(changes__contains=[{'field': field}])
    urls = {'board': 'board_detail', 'card': 'card_detail', 'organization': 'organization_detail',
            'assistant': 'assistant_detail'}
    return render(request, 'activity/history.html', {
        'page_title': _('History of %(name)s') % {'name': target}, 'page': paginate(request, entries),
        'fields': sorted(fields.items(), key=lambda item: item[1]), 'selected_field': field,
        # In a dialog, only the card has a previous step. The others open over their own page.
        'back_url': '' if request.is_dialog and object_type != 'card' else reverse(
            urls[object_type], args=[target.uuid]),
    })
