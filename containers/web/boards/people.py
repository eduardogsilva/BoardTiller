from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from activity.queries import get_visible_entries
from assistants.models import Assistant
from boards.models import Board, Card, Sprint
from core.http import parse_uuid
from integrations.models import Integration
from tenancy.services import get_members

COMMON_BOARDS_SIZE = 5
RECENT_ACTIVITY = timedelta(minutes=1)


def get_member(board, person):
    return next((member for member in get_members(board) if member['user'] == person), None)


def count_cards(board, person):
    """Open and overdue cards of a person, among those the board displays."""
    cards = Card.objects.filter(
        column__board=board, column__archived_at=None, archived_at=None, assignees=person, completed=False)
    if board.is_scrum:
        cards = cards.filter(sprint__status=Sprint.Status.ACTIVE)
    return {'open': cards.count(), 'overdue': cards.filter(due_date__lt=timezone.localdate()).count()}


@login_required
def person_card(request, user_uuid):
    """A summary of a person or an assistant, limited to what the reader can access."""
    person = get_object_or_404(get_user_model(), uuid=user_uuid)
    context = {
        'person': person,
        'assistant': Assistant.objects.filter(user=person).select_related('tenant__owner').first(),
        'can_manage_assistant': Assistant.objects.accessible_by(request.user).filter(user=person).exists(),
    }
    context['managed_integration'] = Integration.objects.accessible_by(request.user).filter(user=person).first()
    if request.GET.get('board'):
        board = Board.objects.get_accessible_or_404(request.user, uuid=parse_uuid(request.GET['board']))
        member = get_member(board, person)
        last_entry = get_visible_entries(request.user, board, Q(board_uuid=board.uuid, user=person)).first()
        if member is None and last_entry is None:
            raise Http404
        context.update(board=board, member=member, last_entry=last_entry,
            is_recent=bool(last_entry) and timezone.now() - last_entry.created < RECENT_ACTIVITY, cards=count_cards(board, person))
    else:
        boards = Board.objects.accessible_by(request.user).accessible_by(person).order_by('name')
        if not boards:
            raise Http404
        context.update(
            boards=[(board, get_member(board, person)) for board in boards[:COMMON_BOARDS_SIZE]],
            boards_hidden=max(len(boards) - COMMON_BOARDS_SIZE, 0))
    return render(request, 'boards/person_card.html', context)
