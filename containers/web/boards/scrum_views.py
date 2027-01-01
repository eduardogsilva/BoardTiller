from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.http import require_POST

from boards import scrum, services
from boards.charts import build_burndown, build_velocity
from boards.forms import EpicForm, SprintForm
from boards.models import Card, Epic, Sprint
from boards.queries import with_counts
from boards.views import BOARD_REFRESH_SECONDS, get_before, get_board, get_card, get_refresh_querysets, run
from core.actor import Actor
from core.forms import add_validation_errors
from core.http import parse_uuid, redirect_page
from core.pagination import paginate
from core.permissions import CARDS_MANAGE, EPICS_MANAGE, SPRINTS_MANAGE
from core.refresh import AutoRefresh
from tenancy.access import require_permission, user_can


def get_scrum_board(request, board_uuid, permission=None):
    """These pages exist only while the board is in Scrum mode."""
    board = get_board(request, board_uuid)
    if not board.is_scrum:
        raise Http404
    if permission:
        require_permission(request.user, permission, board)
    return board


def get_sprint(request, sprint_uuid):
    sprint = Sprint.objects.get_editable_or_404(request.user, uuid=sprint_uuid)
    if not sprint.board.is_scrum:
        raise Http404
    return sprint


@login_required
def backlog(request, board_uuid):
    """The cards without a sprint and the sprints that are not completed."""
    board = get_scrum_board(request, board_uuid)
    auto_refresh = AutoRefresh(
        request, AutoRefresh.UPDATED, every=BOARD_REFRESH_SECONDS, querysets=get_refresh_querysets(board))
    if auto_refresh.is_unchanged:
        return HttpResponse(status=204)
    sections = []
    sprints = list(board.sprints.exclude(status=Sprint.Status.COMPLETED))
    sprints.sort(key=lambda sprint: sprint.status != Sprint.Status.ACTIVE)
    for sprint in [*sprints, None]:
        cards = list(with_counts(scrum.get_plan_cards(board, sprint)).select_related('column'))
        sections.append({
            'sprint': sprint, 'cards': cards, 'points': sum(card.points or 0 for card in cards),
            'completed': sum(card.points or 0 for card in cards if card.completed)})
    return auto_refresh.render('scrum/backlog.html', 'scrum/includes/backlog_block.html', {
        'page_title': _('Backlog'), 'board': board, 'sections': sections, 'types': Card.Type.choices,
        'has_columns': services.active_columns(board).exists(),
        'can_edit_cards': user_can(request.user, CARDS_MANAGE, board),
        'can_edit_sprints': user_can(request.user, SPRINTS_MANAGE, board),
        'can_edit_epics': user_can(request.user, EPICS_MANAGE, board),
    })


@require_POST
@login_required
def backlog_card_create(request, board_uuid):
    board = get_scrum_board(request, board_uuid)
    column = services.active_columns(board).first()
    if column is None:
        messages.error(request, _('Add a column to the board first.'))
        return redirect_page(request, 'backlog', board.uuid)
    values = {'type': request.POST.get('type', Card.Type.TASK)}
    if values['type'] == Card.Type.STORY:
        values['description'] = _('As a ..., I want ..., so that ...')
    run(request, services.create_card, column, request.POST.get('title', '').strip(), **values)
    return redirect_page(request, 'backlog', board.uuid)


@login_required
def card_plan(request, card_uuid):
    """Moves a card after dragging it in the backlog, or from the form that also works on phones."""
    card = Card.objects.get_editable_or_404(request.user, uuid=card_uuid)
    board = get_scrum_board(request, card.scope_board.uuid)
    sprints = board.sprints.exclude(status=Sprint.Status.COMPLETED)
    if request.method == 'POST':
        sprint = None
        if request.POST.get('sprint'):
            sprint = Sprint.objects.get_accessible_or_404(request.user, uuid=parse_uuid(request.POST['sprint']))
        position = 0 if request.POST.get('placement') == 'top' else None
        run(request, scrum.plan_card, get_card(request, card.uuid), sprint, position=position, before=get_before(request))
        return redirect_page(request, 'backlog', board.uuid)
    return render(request, 'scrum/card_plan.html', {
        'card': card, 'sprints': sprints, 'page_title': _('Move card'),
        'back_url': reverse('backlog', args=[board.uuid])})


# Epics

@login_required
def epic_manage(request, board_uuid, epic_uuid=None):
    """Lists the epics of a board, with the form that adds or edits one."""
    board = get_scrum_board(request, board_uuid)
    can_edit = user_can(request.user, EPICS_MANAGE, board)
    epic = Epic.objects.get_editable_or_404(request.user, uuid=epic_uuid, board=board) if epic_uuid else None
    if request.method == 'POST':
        require_permission(request.user, EPICS_MANAGE, board)
    form = EpicForm(request.POST or None, instance=epic)
    if form.is_valid():
        try:
            scrum.save_epic(
                Actor.from_request(request), board, Epic.objects.get(uuid=epic.uuid) if epic else None,
                **form.cleaned_data)
        except ValidationError as error:
            add_validation_errors(form, error)
        else:
            messages.success(request, _('Epic saved.'))
            return redirect('epic_list', board.uuid)
    return render(request, 'scrum/epics.html', {
        'board': board, 'epics': scrum.get_epics(board), 'form': form, 'epic': epic, 'can_edit': can_edit,
        'page_title': _('Epics'), 'back_url': reverse('backlog', args=[board.uuid])})


@login_required
def epic_delete(request, epic_uuid):
    epic = Epic.objects.get_editable_or_404(request.user, uuid=epic_uuid)
    board = get_scrum_board(request, epic.board.uuid)
    if request.method == 'POST':
        run(request, scrum.delete_epic, epic, success=_('Epic deleted.'))
        return redirect('epic_list', board.uuid)
    cards = epic.cards.count()
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('Epic'), 'object_name': epic.name, 'cancel_url': reverse('epic_list', args=[board.uuid]),
        'consequences': [ngettext(
            '%(count)d card will no longer have an epic.', '%(count)d cards will no longer have an epic.', cards) % {
                'count': cards}] if cards else []})


# Sprints

@login_required
def sprint_manage(request, board_uuid, sprint_uuid=None):
    board = get_scrum_board(request, board_uuid, SPRINTS_MANAGE)
    sprint = Sprint.objects.get_editable_or_404(request.user, uuid=sprint_uuid, board=board) if sprint_uuid else None
    form = SprintForm(request.POST or None, instance=sprint, initial=None if sprint else scrum.suggest_sprint(board))
    if form.is_valid():
        actor = Actor.from_request(request)
        try:
            if sprint:
                scrum.update_sprint(actor, get_sprint(request, sprint_uuid), form.cleaned_data)
            else:
                scrum.create_sprint(actor, board, **form.cleaned_data)
        except ValidationError as error:
            add_validation_errors(form, error)
        else:
            messages.success(request, _('Sprint saved.'))
            return redirect_page(request, 'backlog', board.uuid)
    can_delete = sprint and sprint.status == Sprint.Status.PLANNED
    return render(request, 'generic_form.html', {
        'form': form, 'page_title': _('Edit sprint') if sprint else _('New sprint'),
        'cancel_url': reverse('backlog', args=[board.uuid]),
        'delete_url': reverse('sprint_delete', args=[sprint_uuid]) if can_delete else ''})


@require_POST
@login_required
def sprint_start(request, sprint_uuid):
    sprint = get_sprint(request, sprint_uuid)
    if run(request, scrum.start_sprint, sprint, success=_('Sprint started.')):
        return redirect_page(request, 'board_detail', sprint.board.uuid)
    return redirect_page(request, 'backlog', sprint.board.uuid)


@login_required
def sprint_complete(request, sprint_uuid):
    """Shows what was completed and asks where the other cards go."""
    sprint = get_sprint(request, sprint_uuid)
    board = sprint.board
    if request.method == 'POST':
        target = None
        if request.POST.get('target'):
            target = Sprint.objects.get_accessible_or_404(request.user, uuid=parse_uuid(request.POST['target']))
        if run(request, scrum.complete_sprint, sprint, target, success=_('Sprint completed.')):
            return redirect_page(request, 'sprint_report', board.uuid)
        return redirect_page(request, 'backlog', board.uuid)
    numbers = scrum.measure(sprint)
    return render(request, 'scrum/sprint_complete.html', {
        'sprint': sprint, 'numbers': numbers, 'pending': numbers['cards'] - numbers['cards_completed'],
        'targets': board.sprints.filter(status=Sprint.Status.PLANNED), 'page_title': _('Complete sprint'),
        'back_url': reverse('backlog', args=[board.uuid])})


@login_required
def sprint_delete(request, sprint_uuid):
    sprint = get_sprint(request, sprint_uuid)
    board = sprint.board
    if request.method == 'POST':
        run(request, scrum.delete_sprint, sprint, success=_('Sprint deleted.'))
        return redirect_page(request, 'backlog', board.uuid)
    cards = sprint.cards.count()
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('Sprint'), 'object_name': sprint.name,
        'cancel_url': reverse('sprint_manage', args=[board.uuid, sprint.uuid]),
        'consequences': [ngettext(
            '%(count)d card will return to the backlog.', '%(count)d cards will return to the backlog.', cards) % {
                'count': cards}] if cards else []})


@login_required
def sprint_report(request, board_uuid):
    """The burndown of a sprint, the velocity and the completed sprints."""
    board = get_scrum_board(request, board_uuid)
    sprints = board.sprints.exclude(status=Sprint.Status.PLANNED).order_by('-start_date', '-created')
    if request.GET.get('sprint'):
        sprint = Sprint.objects.get_accessible_or_404(
            request.user, uuid=parse_uuid(request.GET['sprint']), board=board)
    else:
        sprint = sprints.first()
    burndown = None
    if sprint and sprint.status != Sprint.Status.PLANNED:
        data = scrum.get_burndown(sprint)
        burndown = {**build_burndown(data['days']), 'unit': data['unit']}
    velocity = scrum.get_velocity(board)
    return render(request, 'scrum/report.html', {
        'page_title': _('Sprint report'), 'board': board, 'sprint': sprint, 'burndown': burndown,
        'velocity': build_velocity(velocity) if velocity else None, 'page': paginate(request, sprints)})
