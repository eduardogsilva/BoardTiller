from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext as _

from activity.forms import ActivityFilterForm
from activity.models import ActivityEntry
from activity.queries import add_links, get_visible_entries
from assistants.models import Assistant
from boards.models import Board, Card
from core.http import parse_uuid
from core.pagination import paginate
from core.permissions import ACTIVITY_VIEW
from integrations.models import Integration
from tenancy.access import require_permission
from tenancy.models import Organization

HISTORY_MODELS = {'board': Board, 'card': Card, 'organization': Organization, 'assistant': Assistant,
                  'integration': Integration}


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
    page = paginate(request, entries)
    page.object_list = add_links(request.user, page)
    return render(request, 'activity/log.html', {
        'page_title': _('Activity'), 'form': form, 'page': page,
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
    elif object_type in ('assistant', 'integration'):
        condition = Q(user=target.user) | Q(object_uuid=target.uuid) | Q(
            parent_uuid=target.uuid)
    elif object_type == 'organization':
        require_permission(request.user, ACTIVITY_VIEW, target)
        condition = Q(organization=target)
    else:
        condition = Q(object_uuid=target.uuid) | Q(parent_uuid=target.uuid)
    entries = get_visible_entries(request.user, target, condition)
    fields = {
        change['field']: change['label'] for changes in entries.values_list('changes', flat=True) for change in changes
    }
    people = dict(entries.exclude(user=None).order_by('created').values_list('user__uuid', 'user_name'))
    field = request.GET.get('field', '')
    person = request.GET.get('person', '')
    if person:
        entries = entries.filter(user__uuid=parse_uuid(person))
    if field:
        entries = entries.filter(changes__changes_field=field)
    urls = {'board': 'board_detail', 'card': 'card_detail', 'organization': 'organization_detail',
            'assistant': 'assistant_detail', 'integration': 'integration_detail'}
    page = paginate(request, entries)
    page.object_list = add_links(request.user, page)
    return render(request, 'activity/history.html', {
        'page_title': _('History of %(name)s') % {'name': target}, 'page': page,
        'fields': sorted(fields.items(), key=lambda item: item[1]), 'selected_field': field,
        'people': sorted(people.items(), key=lambda item: item[1].lower()), 'selected_person': person,
        # In a dialog, only the card has a previous step. The others open over their own page.
        'back_url': '' if request.is_dialog and object_type != 'card' else reverse(
            urls[object_type], args=[target.uuid]),
    })
