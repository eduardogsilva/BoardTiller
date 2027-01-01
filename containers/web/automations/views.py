from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from automations import services
from automations.catalog import VARIABLES
from automations.describe import Names, describe_actions, describe_conditions, describe_trigger
from automations.engine import preview
from automations.forms import AutomationForms, DuplicateAutomationForm
from automations.models import Automation, AutomationRun
from automations.suggestions import get_suggestions
from boards.models import Board, Card
from core.actor import Actor
from core.forms import add_validation_errors
from core.http import parse_uuid
from core.pagination import paginate
from core.permissions import AUTOMATIONS_MANAGE
from tenancy.access import require_permission, user_can


def get_automation(request, automation_uuid):
    return Automation.objects.get_editable_or_404(request.user, uuid=automation_uuid)


@login_required
def automation_list(request, board_uuid):
    """Everyone who sees the board can see what its automations do."""
    board = Board.objects.get_accessible_or_404(request.user, uuid=board_uuid)
    names = Names(board)
    automations = list(board.automations.all())
    for automation in automations:
        automation.trigger_text = describe_trigger(automation, names)
        automation.condition_texts = describe_conditions(automation, names)
        automation.action_texts = describe_actions(automation, names)
        automation.last_run = automation.runs.first()
    can_manage = user_can(request.user, AUTOMATIONS_MANAGE, board)
    return render(request, 'automations/list.html', {
        'page_title': _('Automations'), 'board': board, 'automations': automations, 'can_manage': can_manage,
        'types': Automation.Type.choices, 'suggestions': get_suggestions(board) if can_manage else {},
    })


@login_required
def automation_create(request, board_uuid, type):
    board = Board.objects.get_accessible_or_404(request.user, uuid=board_uuid)
    require_permission(request.user, AUTOMATIONS_MANAGE, board)
    if type not in Automation.Type.values:
        raise Http404
    suggestion = get_suggestions(board).get(request.GET.get('suggestion'))
    if suggestion and suggestion['type'] != type:
        raise Http404
    return edit(request, board, type, None, suggestion)


@login_required
def automation_manage(request, automation_uuid):
    automation = get_automation(request, automation_uuid)
    return edit(request, automation.board, automation.type, automation, {
        'name': automation.name, 'trigger': automation.trigger, 'conditions': automation.conditions,
        'actions': automation.actions})


def edit(request, board, type, automation, initial):
    forms = AutomationForms(board, type, request.POST or None, initial)
    if request.method == 'POST' and forms.is_valid():
        actor = Actor.from_request(request)
        try:
            if automation:
                services.update_automation(actor, automation, forms.get_values())
            else:
                services.create_automation(actor, board, type, **forms.get_values())
        except ValidationError as error:
            forms.name.add_error(None, error)
        else:
            messages.success(request, _('Automation saved.'))
            return redirect('automation_list', board.uuid)
    label = Automation.Type(type).label
    return render(request, 'automations/form.html', {
        'page_title': automation.name if automation else _('New automation'), 'board': board, 'forms': forms,
        'automation': automation, 'type': type, 'type_label': label, 'variables': VARIABLES,
        'zone': automation.timezone if automation else request.user.timezone or settings.TIME_ZONE,
        'uses_all_cards': type in (Automation.Type.SCHEDULE, Automation.Type.BOARD_BUTTON),
    })


@require_POST
@login_required
def automation_toggle(request, automation_uuid):
    automation = get_automation(request, automation_uuid)
    automation = services.update_automation(
        Actor.from_request(request), automation, {'is_enabled': not automation.is_enabled})
    messages.success(
        request, _('Automation enabled.') if automation.is_enabled else _('Automation disabled.'))
    return redirect('automation_list', automation.board.uuid)


@login_required
def automation_duplicate(request, automation_uuid):
    automation = get_automation(request, automation_uuid)
    form = DuplicateAutomationForm(request.POST or None, user=request.user, automation=automation)
    if form.is_valid():
        board = form.cleaned_data['board']
        actor = Actor.from_request(request)
        try:
            if board == automation.board:
                copy = services.duplicate_automation(actor, automation)
            else:
                copy = services.duplicate_to_board(actor, automation, board)
        except ValidationError as error:
            add_validation_errors(form, error)
        else:
            messages.success(request, _('Automation duplicated. The copy is disabled.'))
            return redirect('automation_manage', copy.uuid)
    return render(request, 'generic_form.html', {
        'form': form, 'page_title': _('Duplicate automation'), 'submit_label': _('Duplicate'),
        'cancel_url': reverse('automation_list', args=[automation.board.uuid]),
    })


@login_required
def automation_preview(request, automation_uuid):
    """The cards that the automation would change now, before starting it."""
    automation = get_automation(request, automation_uuid)
    return render(request, 'automations/preview.html', {
        'page_title': _('Preview of %(name)s') % {'name': automation.name}, 'automation': automation,
        'action_texts': describe_actions(automation, Names(automation.board)), 'preview': preview(automation),
        'can_run': automation.type == Automation.Type.SCHEDULE or (
            automation.type == Automation.Type.BOARD_BUTTON and automation.is_enabled),
    })


@require_POST
@login_required
def automation_draft_preview(request, board_uuid, type):
    """The same, for the values of a form that was not saved."""
    board = Board.objects.get_accessible_or_404(request.user, uuid=board_uuid)
    require_permission(request.user, AUTOMATIONS_MANAGE, board)
    if type not in Automation.Type.values:
        raise Http404
    forms = AutomationForms(board, type, request.POST)
    found = None
    if forms.can_preview():
        found = preview(Automation(
            board=board, type=type, trigger=forms.trigger.get_trigger(), conditions=forms.conditions.get_conditions(),
            actions=forms.actions.get_actions(), timezone=request.user.timezone))
    return render(request, 'automations/includes/preview.html', {'preview': found})


@login_required
def automation_delete(request, automation_uuid):
    automation = get_automation(request, automation_uuid)
    board = automation.board
    if request.method == 'POST':
        services.delete_automation(Actor.from_request(request), automation)
        messages.success(request, _('Automation deleted.'))
        return redirect('automation_list', board.uuid)
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('Automation'), 'object_name': automation.name,
        'cancel_url': reverse('automation_list', args=[board.uuid]),
    })


@login_required
def automation_runs(request, automation_uuid):
    automation = Automation.objects.get_accessible_or_404(request.user, uuid=automation_uuid)
    return render(request, 'automations/runs.html', {
        'page_title': _('Runs of %(name)s') % {'name': automation.name}, 'automation': automation,
        'page': paginate(request, automation.runs.all()),
    })


@require_POST
@login_required
def automation_run(request, automation_uuid):
    """The buttons of cards and boards, and the early start of a scheduled automation."""
    automation = Automation.objects.get_accessible_or_404(request.user, uuid=automation_uuid)
    card = None
    if request.POST.get('card'):
        card = Card.objects.get_accessible_or_404(request.user, uuid=parse_uuid(request.POST['card']))
    try:
        result = services.start(Actor.from_request(request), automation, card)
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
    else:
        if result.status == AutomationRun.Status.FAILED:
            messages.error(request, f'{automation.name}: {result.error}')
        elif result.status == AutomationRun.Status.SKIPPED:
            messages.info(request, _('%(name)s: no cards match the conditions.') % {'name': automation.name})
        else:
            messages.success(request, _('%(name)s: completed.') % {'name': automation.name})
    if card:
        return redirect('card_detail', card.uuid)
    if automation.type == Automation.Type.BOARD_BUTTON:
        return redirect('board_detail', automation.board.uuid)
    return redirect('automation_list', automation.board.uuid)
