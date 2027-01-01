from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from boards import finding
from boards.models import Board
from boards.queries import MAX_SEARCH
from boards.views import get_board, get_preference, redirect_to_board
from core.refresh import AutoRefresh


@login_required
def search(request):
    text = request.GET.get('q', '').strip()[:MAX_SEARCH]
    context = {'page_title': _('Search'), 'search': text}
    if text:
        context['boards'], context['cards'], context['total'] = finding.search(request.user, text)
    return render(request, 'boards/search.html', context)


@login_required
def my_cards(request):
    cards = finding.get_my_cards(request.user)
    auto_refresh = AutoRefresh(request, AutoRefresh.UPDATED, querysets=[
        cards, finding.get_pending_decisions(request.user), Board.objects.accessible_by(request.user)])
    decisions = list(finding.with_details(finding.get_pending_decisions(request.user)).order_by('updated'))
    found = finding.with_details(cards).exclude(
        uuid__in=[card.uuid for card in decisions]).order_by('due_date', 'created')
    groups = finding.group_by_due_date(found)
    if decisions:
        groups.insert(0, {'name': _('Waiting for a decision'), 'cards': decisions})
    return auto_refresh.render('boards/my_cards.html', 'boards/includes/my_cards_block.html', {
        'page_title': _('My cards'), 'groups': groups})


@require_POST
@login_required
def board_favorite(request, board_uuid):
    board = get_board(request, board_uuid)
    preference = get_preference(request.user, board)
    preference.is_favorite = request.POST.get('favorite') == 'true'
    preference.save()
    return redirect_to_board(request, board)
