from datetime import datetime, timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from boards.models import Board
from core.http import parse_uuid
from core.pagination import paginate
from notifications.forms import NotificationSettingsForm
from notifications.models import MutedBoard, Notification
from notifications.sentences import describe_notification, get_excerpt
from notifications.services import get_settings, mark_read, save_settings, set_muted

MAX_BROWSER_NOTICES = 5


def get_bell(user):
    return Notification.objects.accessible_by(user).filter(kind__in=get_settings(user).bell)


@login_required
def notification_list(request):
    notifications = get_bell(request.user).select_related('card__column__board', 'entry__user')
    boards = Board.objects.filter(uuid__in=notifications.order_by().values('card__column__board__uuid')).order_by('name')
    board = request.GET.get('board', '')
    only_unread = request.GET.get('unread') == '1'
    if board:
        notifications = notifications.filter(card__column__board__uuid=parse_uuid(board))
    if only_unread:
        notifications = notifications.filter(read_at=None)
    page = paginate(request, notifications)
    for notification in page:
        notification.sentence = describe_notification(notification)
        notification.excerpt = get_excerpt(notification)
    return render(request, 'notifications/list.html', {
        'page_title': _('Notifications'), 'page': page, 'boards': boards, 'selected_board': board,
        'only_unread': only_unread, 'has_unread': get_bell(request.user).filter(read_at=None).exists(),
    })


@require_POST
@login_required
def notification_read_all(request):
    mark_read(request.user)
    return redirect('notification_list')


@never_cache
@login_required
def notification_status(request):
    """The number for the bell and, for the tab that displays browser notifications, the new ones."""
    answer = {'unread': get_bell(request.user).filter(read_at=None).count()}
    if 'after' in request.GET:
        # Changes are visible only after their transaction ends, so the newest seconds wait for the next query.
        until = timezone.now() - timedelta(seconds=2)
        answer['cursor'] = until.isoformat()
        answer['notices'] = []
        try:
            after = datetime.fromisoformat(request.GET['after'])
        except ValueError:
            after = None
        if after and timezone.is_aware(after):
            new = Notification.objects.accessible_by(request.user).filter(
                kind__in=get_settings(request.user).browser, read_at=None, updated__gt=after, updated__lte=until,
            ).select_related('card__column__board', 'entry')[:MAX_BROWSER_NOTICES]
            answer['notices'] = [{
                'title': notification.card.column.board.name,
                'body': '\n'.join(filter(None, [describe_notification(notification), get_excerpt(notification)])),
                'url': reverse('card_detail', args=[notification.card.uuid]), 'tag': str(notification.uuid),
            } for notification in reversed(new)]
    return JsonResponse(answer)


@login_required
def notification_settings(request):
    form = NotificationSettingsForm(request.user, get_settings(request.user), request.POST or None)
    # A form with every option unchecked still sends the token.
    if request.method == 'POST' and form.is_valid():
        values = dict(form.cleaned_data)
        save_settings(request.user, values, values.pop('muted_boards'))
        messages.success(request, _('Notification settings saved.'))
        return redirect('notification_settings')
    return render(request, 'notifications/settings.html', {
        'page_title': _('Notification settings'), 'form': form, 'table': form.get_table(),
        'email_hours': settings.NOTIFICATION_EMAIL_HOURS,
        'muted': {str(uuid) for uuid in form['muted_boards'].value() or []},
        'boards': form.fields['muted_boards'].queryset,
    })


@require_POST
@login_required
def board_mute(request, board_uuid):
    board = Board.objects.get_accessible_or_404(request.user, uuid=board_uuid)
    is_muted = not MutedBoard.objects.filter(user=request.user, board=board).exists()
    set_muted(request.user, board, is_muted)
    messages.success(request, _('Notifications of this board muted.') if is_muted
                     else _('Notifications of this board enabled.'))
    return redirect('board_detail', board.uuid)
