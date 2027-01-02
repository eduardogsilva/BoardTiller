from random import randint
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.forms.models import model_to_dict
from django.http import FileResponse, Http404, HttpResponse, JsonResponse, QueryDict
from django.shortcuts import redirect, render
from django.urls import Resolver404, resolve, reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_POST

from activity.models import ActivityEntry
from activity.queries import RESTRICTED_PERMISSIONS, add_links, get_visible_entries
from activity.sentences import describe, translate_author
from automations.models import Automation
from boards import attachments, backgrounds, copying, scrum, services, unsplash
from boards.display import VIEW_ICONS, display, parse_start
from boards.finding import save_opened
from boards.forms import (
    BackgroundForm, BoardFilterForm, BoardForm, CardForm, ColumnForm, CommentForm, DisplayForm, DuplicateBoardForm,
    FunctionsForm, LabelForm, DecisionForm, NewCardForm, NewColumnForm, PLANNING_FIELDS,
)
from boards.models import (
    Attachment, Board, BoardBackground, BoardPreference, Card, Checklist, ChecklistItem, Column, Comment, Label,
)
from boards.queries import MAX_SEARCH, filter_cards, get_columns, with_counts
from boards.table_display import display_table, select_filter, select_option
from boards.versions import compare, get_versions
from core.actor import ORIGIN_AUTOMATIC, Actor
from core.colors import COLOR_CHOICES
from core.exceptions import ConflictError
from core.forms import add_validation_errors
from core.http import parse_uuid, redirect_page
from core.markdown import render_markdown
from core.permissions import (
    BOARDS_CREATE, BOARDS_MANAGE, CARDS_MANAGE, COLUMNS_MANAGE, COMMENTS_MANAGE, LABELS_MANAGE, MEMBERS_MANAGE,
)
from core.refresh import AutoRefresh
from notifications.models import MutedBoard
from notifications.services import mark_read
from tenancy.access import require_permission, user_can
from tenancy.models import Organization, RoleAssignment
from tenancy.services import get_board_users, get_members

# People and assistants work on a board at the same time, so it follows a faster pace than other pages.
BOARD_REFRESH_SECONDS = 5
RECENT_ACTIVITY_SIZE = 30
ART_OPTIONS_PER_STYLE = 3
PHOTO_PAGES = 50
ARCHIVABLE = {'card': Card, 'column': Column}
MAX_PREVIEW = Card._meta.get_field('description').max_length
# The fields changed together in the page of a card.
CARD_FIELDS = {
    'title': ['title'], 'description': ['description'], 'dates': ['start_date', 'due_date'], 'labels': ['labels'],
    'assignees': ['assignees'], 'planning': PLANNING_FIELDS,
}


def run(request, service, *args, success='', action='', **kwargs):
    """Runs a change sent by a button or a short form, and shows validation errors as a message.

    The action of the message is the address of its Undo button, or a link in the format "label|address".
    """
    try:
        service(Actor.from_request(request), *args, **kwargs)
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
        return False
    if success:
        messages.success(request, success, extra_tags=action)
    return True


def redirect_to_board(request, board):
    """Back to the board, keeping the filters of the page that sent the change."""
    url = reverse('board_detail', args=[board.uuid])
    origin = urlsplit(request.headers.get('HX-Current-URL') or request.headers.get('Referer', ''))
    query = QueryDict(origin.query if origin.path == url else '', mutable=True)
    if 'date' in request.POST:
        # The current day has no date in the address, so the page opens on the current day tomorrow too.
        today = timezone.localdate()
        selected = parse_start(request.POST, 'date', today)
        query.pop('date', None)
        if selected != today:
            query['date'] = selected
    return redirect(f'{url}?{query.urlencode()}' if query else url)


def get_origin(request, board):
    """The page that sent the change, such as the backlog or a search, or the board when it was the page of a card."""
    origin = urlsplit(request.headers.get('HX-Current-URL') or request.headers.get('Referer', ''))
    address = f'{origin.path}?{origin.query}' if origin.query else origin.path
    try:
        is_page = not resolve(origin.path).url_name.startswith('card_')
    except Resolver404:
        is_page = False
    if is_page and origin.netloc == request.get_host() and url_has_allowed_host_and_scheme(address, allowed_hosts=None):
        return address
    return reverse('board_detail', args=[board.uuid])


def get_board(request, board_uuid):
    return Board.objects.get_accessible_or_404(request.user, uuid=board_uuid)


def get_preference(user, board):
    """A new one is saved only when the person changes it."""
    return BoardPreference.objects.filter(user=user, board=board).first() or BoardPreference(user=user, board=board)


def get_refresh_querysets(board):
    """Every change in a board marks the board as updated. Roles change who can do what in it."""
    return [
        Board.objects.filter(uuid=board.uuid),
        RoleAssignment.objects.filter(board=board) | RoleAssignment.objects.filter(organization=board.organization),
    ]


def get_notice(request, auto_refresh, entries):
    """What other people and assistants changed since the page was last updated."""
    if auto_refresh.page_updated_at is None:
        return ''
    recent = list(entries.filter(created__gt=auto_refresh.page_updated_at).exclude(
        user=request.user).select_related('organization')[:20])
    if not recent:
        return ''
    if len(recent) == 1:
        return f'{translate_author(recent[0].user_name)} {describe(recent[0])}.'
    names = ', '.join(sorted({translate_author(entry.user_name) for entry in recent}))
    return _('%(count)d changes by %(names)s.') % {'count': len(recent), 'names': names}


def get_filters(board, values, users):
    """The form of the filters and the values that select the cards."""
    form = BoardFilterForm(values or None, board=board, users=users)
    if not form.is_valid():
        return form, {}
    values = form.cleaned_data
    return form, {
        'search': values['q'], 'label': values['label'], 'assignee': values['assignee'], 'due': values['due'],
        'epic': values.get('epic'), 'is_waiting': bool(values['decision'])}


@login_required
def board_detail(request, board_uuid):
    board = get_board(request, board_uuid)
    if 'X-Refresh-Version' not in request.headers:
        save_opened(request.user, board)
    auto_refresh = AutoRefresh(request, AutoRefresh.UPDATED, every=BOARD_REFRESH_SECONDS, querysets=[
        *get_refresh_querysets(board), BoardPreference.objects.filter(user=request.user, board=board)])
    if auto_refresh.is_unchanged:
        return HttpResponse(status=204)
    members = get_members(board)
    form, filters = get_filters(board, request.GET, [member['user'] for member in members])
    entries = ActivityEntry.objects.filter(board_uuid=board.uuid).exclude(permission__in=RESTRICTED_PERMISSIONS)
    background = BoardBackground.objects.accessible_by(request.user).filter(board=board).first()
    preference = get_preference(request.user, board)
    if not preference.timeline_titles:
        is_phone = 'Mobi' in request.headers.get('User-Agent', '')
        preference.timeline_titles = preference.TimelineTitles.COLUMN if is_phone else preference.TimelineTitles.BARS
    columns = list(get_columns(board, **filters))
    groups = BoardPreference.Group.choices
    if board.is_scrum:
        for column in columns:
            column.points_total = sum(card.points or 0 for card in column.active_cards)
    else:
        groups = [choice for choice in groups if choice[0] != BoardPreference.Group.EPIC]
        if preference.group == BoardPreference.Group.EPIC:
            preference.group = BoardPreference.Group.NONE
    return auto_refresh.render('boards/board.html', 'boards/includes/board_block.html', {
        **display(request.GET, preference, columns),
        'page_title': board.name, 'board': board, 'background': background, 'columns': columns, 'members': members,
        'preference': preference, 'views': VIEW_ICONS, 'groups': groups,
        'sprint': services.get_active_sprint(board),
        'search': filters.get('search', ''),
        'filter_form': form, 'is_filtered': any(filters.values()),
        'matches': [column for column in columns if column.active_cards] if any(filters.values()) else [],
        'matches_total': sum(len(column.active_cards) for column in columns),
        'can_manage': user_can(request.user, BOARDS_MANAGE, board),
        'can_duplicate': Organization.objects.allowing(request.user, BOARDS_CREATE).filter(tenant=board.tenant).exists(),
        'can_share': user_can(request.user, MEMBERS_MANAGE, board),
        'can_edit_columns': user_can(request.user, COLUMNS_MANAGE, board),
        'can_edit_labels': user_can(request.user, LABELS_MANAGE, board),
        'can_edit_cards': user_can(request.user, CARDS_MANAGE, board),
        'recent_activity': add_links(request.user, get_visible_entries(
            request.user, board, Q(board_uuid=board.uuid))[:RECENT_ACTIVITY_SIZE]),
        'board_buttons': board.automations.filter(type=Automation.Type.BOARD_BUTTON, is_enabled=True),
        'is_muted': MutedBoard.objects.filter(user=request.user, board=board).exists(),
        'can_leave': RoleAssignment.objects.filter(board=board, user=request.user).exists(),
    }, notice=get_notice(request, auto_refresh, entries))


@require_POST
@login_required
def board_display(request, board_uuid):
    """The view and the grouping selected by this person."""
    board = get_board(request, board_uuid)
    preference = get_preference(request.user, board)
    values = {**model_to_dict(preference, fields=DisplayForm.Meta.fields), **request.POST.dict()}
    form = DisplayForm(values, instance=preference)
    if form.is_valid():
        form.save()
    return redirect_to_board(request, board)


def create_board(request, actor, values):
    source = values.pop('source')
    if source in dict(copying.BOARD_TEMPLATES):
        return copying.create_from_template(actor, template=source, **values)
    return copying.duplicate_board(actor, get_board(request, source), **values)


@login_required
def board_duplicate(request, board_uuid):
    board = get_board(request, board_uuid)
    form = DuplicateBoardForm(request.POST or None, user=request.user, board=board, initial={
        'name': copying.get_copy_name(board.name, 100), 'organization': board.organization.uuid,
        'color': services.suggest_color(board.organization)})
    if form.is_valid():
        try:
            new = copying.duplicate_board(Actor.from_request(request), board, **form.cleaned_data)
        except ValidationError as error:
            add_validation_errors(form, error)
        else:
            messages.success(request, _('Board duplicated.'))
            return redirect_page(request, 'board_detail', new.uuid)
    return render(request, 'generic_form.html', {
        'form': form, 'page_title': _('Duplicate board'), 'submit_label': _('Duplicate'), 'closes_dialog': True,
        'focus_first': True, 'cancel_url': reverse('board_detail', args=[board.uuid]),
    })


@require_POST
@login_required
def column_duplicate(request, column_uuid):
    column = Column.objects.get_accessible_or_404(request.user, uuid=column_uuid)
    run(request, copying.duplicate_column, column, success=_('Column duplicated.'))
    return redirect_to_board(request, column.board)


@require_POST
@login_required
def card_duplicate(request, card_uuid):
    card = get_card(request, card_uuid)
    try:
        card = copying.duplicate_card(Actor.from_request(request), card)
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
    else:
        messages.success(request, _('Card duplicated. This is the copy.'))
    return redirect('card_detail', card.uuid)


@login_required
def board_manage(request, board_uuid=None):
    board = Board.objects.get_editable_or_404(request.user, uuid=board_uuid) if board_uuid else None
    initial = {}
    if board is None and request.GET.get('organization'):
        organization = Organization.objects.get_accessible_or_404(
            request.user, uuid=parse_uuid(request.GET['organization']))
        require_permission(request.user, BOARDS_CREATE, organization)
        initial = {'organization': organization.uuid}
    form = BoardForm(request.POST or None, instance=board, initial=initial, user=request.user)
    functions_form = FunctionsForm(request.POST or None, instance=board) if board else None
    if form.is_valid() and (functions_form is None or functions_form.is_valid()):
        actor = Actor.from_request(request)
        try:
            if board:
                # The form already changed the object, and the service compares it with the saved values.
                with transaction.atomic():
                    scrum.set_functions(actor, get_board(request, board.uuid), functions_form.cleaned_data)
                    board = services.update_board(actor, get_board(request, board.uuid), form.cleaned_data)
            else:
                board = create_board(request, actor, dict(form.cleaned_data))
        except ValidationError as error:
            add_validation_errors(form, error)
        else:
            messages.success(request, _('Board saved.'))
            return redirect_page(request, 'board_detail', board.uuid)
    return render(request, 'generic_form.html', {
        'form': form, 'extra_form': functions_form, 'extra_title': _('Functions'),
        'closes_dialog': True, 'focus_first': board_uuid is None,
        'page_title': _('Edit board') if board_uuid else _('New board'),
        'cancel_url': reverse('board_detail', args=[board_uuid]) if board_uuid else reverse('home'),
        'delete_url': reverse('board_delete', args=[board_uuid]) if board_uuid else '',
    })


@login_required
def board_delete(request, board_uuid):
    board = Board.objects.get_editable_or_404(request.user, uuid=board_uuid)
    if request.method == 'POST':
        services.delete_board(Actor.from_request(request), board)
        messages.success(request, _('Board deleted.'))
        return redirect_page(request, 'home')
    columns = board.columns.count()
    cards = Card.objects.filter(column__board=board).count()
    people = RoleAssignment.objects.filter(board=board).count()
    consequences = []
    if columns:
        consequences.append(ngettext(
            '%(count)d column will be deleted.', '%(count)d columns will be deleted.', columns) % {'count': columns})
    if cards:
        consequences.append(ngettext(
            '%(count)d card will be deleted, including archived cards.',
            '%(count)d cards will be deleted, including archived cards.', cards) % {'count': cards})
    if people:
        consequences.append(ngettext(
            '%(count)d member will lose access.', '%(count)d members will lose access.', people) % {'count': people})
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('Board'), 'object_name': board.name, 'consequences': consequences,
        'cancel_url': reverse('board_manage', args=[board.uuid]),
    })


def choose_background(request, board, values):
    """Applies the chosen option and returns whether it was possible."""
    style, photo, options = values['style'], None, {}
    if style == BoardBackground.PHOTO:
        try:
            photo = unsplash.get_photo(values['photo'])
        except unsplash.UnsplashError as error:
            messages.error(request, str(error))
            return False
        options = {
            'photo_code': photo['id'], 'photo_url': photo['image_url'],
            'photographer_name': photo['photographer_name'], 'photographer_url': photo['photographer_url']}
    elif style == BoardBackground.SOLID:
        options = {'color': values['color']}
    elif style:
        options = {'seed': values['seed']}
    if not run(request, services.set_background, board, style, success=_('Background updated.'), **options):
        return False
    if photo:
        unsplash.track_selection(photo)
    return True


@login_required
def board_background(request, board_uuid):
    board = Board.objects.get_editable_or_404(request.user, uuid=board_uuid)
    has_photos = unsplash.is_enabled()
    if request.method == 'POST' and 'glass_form' in request.POST:
        level = request.POST.get('glass', '')
        level = min(int(level), 100) if level.isdecimal() else board.glass
        # The dialog stays open, to try other levels.
        run(request, services.set_glass, board, level)
        return redirect('board_background', board.uuid)
    elif request.method == 'POST':
        form = BackgroundForm(request.POST)
        if not form.is_valid() or (form.cleaned_data['style'] == BoardBackground.PHOTO and not has_photos):
            messages.error(request, _('Select a background.'))
        elif choose_background(request, board, form.cleaned_data):
            return redirect_page(request, 'board_detail', board.uuid)
    context = {
        'board': board, 'background': BoardBackground.objects.accessible_by(request.user).filter(board=board).first(),
        'has_photos': has_photos, 'is_photo_tab': has_photos and request.GET.get('tab') == 'photos',
        'page_title': _('Appearance'), 'back_url': reverse('board_detail', args=[board.uuid]),
    }
    if context['is_photo_tab']:
        search = request.GET.get('q', '').strip()[:100]
        page = request.GET.get('page', '')
        page = min(max(int(page), 1), PHOTO_PAGES) if page.isdecimal() else 1
        photos, has_more, error = [], False, ''
        try:
            photos, has_more = unsplash.list_photos(search, page)
        except unsplash.UnsplashError as unsplash_error:
            error = str(unsplash_error)
        context.update({
            'photos': photos, 'search': search, 'photo_error': error,
            'previous_page': page - 1, 'next_page': page + 1 if has_more and page < PHOTO_PAGES else 0})
    else:
        context.update({
            'colors': COLOR_CHOICES,
            'art': [(style, label, randint(0, backgrounds.MAX_SEED)) for style, label in BoardBackground.STYLE_CHOICES
                    if style in backgrounds.ART_STYLES for option in range(ART_OPTIONS_PER_STYLE)]})
    return render(request, 'boards/background.html', context)


@login_required
@cache_control(private=True, max_age=31536000, immutable=True)
def background_image(request, style, seed):
    if style not in backgrounds.ART_STYLES or seed > backgrounds.MAX_SEED:
        raise Http404
    return HttpResponse(backgrounds.draw(style, seed), content_type='image/svg+xml')


# Columns

@login_required
def column_create(request, board_uuid):
    """The form at the end of the board, or a dialog in the views without columns."""
    board = get_board(request, board_uuid)
    if request.method == 'POST' and not request.is_dialog:
        run(request, services.create_column, board, request.POST.get('name', '').strip())
        return redirect_to_board(request, board)
    require_permission(request.user, COLUMNS_MANAGE, board)
    form = NewColumnForm(request.POST or None)
    if form.is_valid() and run(request, services.create_column, board, form.cleaned_data['name']):
        return redirect_page(request, 'board_detail', board.uuid)
    return render(request, 'generic_form.html', {
        'form': form, 'page_title': _('New column'), 'closes_dialog': True, 'focus_first': True,
        'cancel_url': reverse('board_detail', args=[board.uuid])})


def get_column(request, column_uuid):
    return Column.objects.get_accessible_or_404(request.user, uuid=column_uuid)


@require_POST
@login_required
def column_update(request, column_uuid):
    column = Column.objects.get_accessible_or_404(request.user, uuid=column_uuid)
    board = column.board
    form = ColumnForm(request.POST, instance=column)
    if form.is_valid():
        run(request, services.update_column, get_column(request, column_uuid), form.cleaned_data)
    else:
        messages.error(request, ' '.join(message for errors in form.errors.values() for message in errors))
    return redirect_to_board(request, column.board)


def get_before(request):
    """The item that follows the new position. Empty means the end."""
    before = request.POST.get('before')
    return parse_uuid(before) if before else None


@require_POST
@login_required
def column_move(request, column_uuid):
    column = Column.objects.get_accessible_or_404(request.user, uuid=column_uuid)
    direction = request.POST.get('direction')
    if direction in ('left', 'right'):
        position = max(0, column.position + (1 if direction == 'right' else -1))
        run(request, services.move_column, column, position=position)
    else:
        run(request, services.move_column, column, before=get_before(request))
    return redirect_to_board(request, column.board)


# Cards

def get_card(request, card_uuid):
    return Card.objects.get_accessible_or_404(request.user, uuid=card_uuid)


@login_required
def card_detail(request, card_uuid):
    card = get_card(request, card_uuid)
    board = card.scope_board
    auto_refresh = AutoRefresh(
        request, AutoRefresh.UPDATED, every=BOARD_REFRESH_SECONDS, querysets=get_refresh_querysets(board))
    if auto_refresh.is_unchanged:
        return HttpResponse(status=204)
    mark_read(request.user, card)
    comments = [
        {'comment': comment, 'can_delete': services.can_delete_comment(request.user, comment)}
        for comment in card.comments.select_related('author')
    ]
    is_active = card.archived_at is None and card.column.archived_at is None
    # The text searched before opening the card, which the page highlights.
    match = request.GET.get('match', '').strip()[:MAX_SEARCH]
    return auto_refresh.render('boards/card.html', 'boards/includes/card_block.html', {
        'page_title': card.title, 'card': with_counts(Card.objects.filter(uuid=card.uuid)).get(), 'board': board,
        'has_versions': len(get_versions(request.user, card)) > 1,
        'table_templates': copying.TABLE_TEMPLATES,
        'match': match, 'selected_row': request.GET.get('row', ''),
        'table_display': display_table(
            card.table, select_option(request, card, 'sort'), bool(match) or bool({'all', 'row'} & request.GET.keys()),
            *select_filter(request, card), match) if hasattr(card, 'table') else None,
        'card_buttons': board.automations.filter(type=Automation.Type.CARD_BUTTON, is_enabled=True),
        'attachments': card.attachments.all(), 'max_file_size': settings.ATTACHMENT_MAX_BYTES,
        'checklists': card.checklists.prefetch_related('items'), 'comments': comments, 'is_active': is_active,
        'can_edit': is_active and user_can(request.user, CARDS_MANAGE, card),
        'can_comment': is_active and user_can(request.user, COMMENTS_MANAGE, card),
        'card_form': CardForm(instance=card, board=board), 'description_limit': MAX_PREVIEW,
        'can_edit_labels': user_can(request.user, LABELS_MANAGE, board),
        'mention_names': sorted({str(user) for user in get_board_users(board)} - {str(request.user)}),
        'can_restore': user_can(request.user, CARDS_MANAGE, card),
    })


@require_POST
@login_required
def card_create(request, column_uuid):
    """The short form at the end of each column."""
    column = Column.objects.get_accessible_or_404(request.user, uuid=column_uuid)
    board = column.board
    # In Scrum mode, the board displays only the active sprint.
    saved = run(request, services.create_card, column, request.POST.get('title', '').strip(),
                sprint=services.get_active_sprint(board))
    response = redirect_to_board(request, board)
    filters = get_filters(board, QueryDict(urlsplit(response.url).query), get_board_users(board))[1]
    if saved and any(filters.values()):
        card = column.cards.order_by('created').last()
        if not filter_cards(Card.objects.filter(uuid=card.uuid), **filters).exists():
            messages.success(request, _('Card added. The current filters hide it.'))
    return response


@login_required
def card_manage(request, card_uuid):
    card = Card.objects.get_editable_or_404(request.user, uuid=card_uuid)
    form = CardForm(request.POST or None, instance=card, board=card.scope_board)
    conflict = None
    if form.is_valid():
        values = dict(form.cleaned_data)
        version = values.pop('version')
        try:
            # The form already changed the object, and the service compares it with the saved values.
            services.update_card(Actor.from_request(request), get_card(request, card.uuid), values, version)
        except ConflictError as error:
            conflict = error
            # Saving again after the warning replaces the newer version.
            form.data = form.data.copy()
            form.data['version'] = error.current.version
        except ValidationError as error:
            add_validation_errors(form, error)
        else:
            messages.success(request, _('Card saved.'))
            return redirect('card_detail', card.uuid)
    return render(request, 'boards/card_form.html', {
        'form': form, 'card': card, 'page_title': _('Edit card'), 'conflict': conflict,
        'cancel_url': reverse('card_detail', args=[card.uuid]),
    }, status=409 if conflict else 200)


@require_POST
@login_required
def card_field(request, card_uuid, group):
    """Changes one group of fields in the page of the card."""
    card = Card.objects.get_editable_or_404(request.user, uuid=card_uuid)
    if group not in CARD_FIELDS:
        raise Http404
    names = CARD_FIELDS[group]
    board = card.scope_board
    form = CardForm(request.POST, instance=card, board=board, only=[*names, 'version'])
    if not form.is_valid():
        messages.error(request, ' '.join(message for errors in form.errors.values() for message in errors))
        return redirect('card_detail', card.uuid)
    values = dict(form.cleaned_data)
    version = values.pop('version')
    try:
        # Only a text may hide the work of another person. The other fields show the current value before the change.
        services.update_card(
            Actor.from_request(request), get_card(request, card.uuid), values,
            version if group == 'description' else None)
    except ConflictError as error:
        current = CardForm(instance=get_card(request, card.uuid), board=board)
        current.initial['description'] = values['description']
        current.initial['version'] = error.current.version
        return render(request, 'boards/card_form.html', {
            'form': current, 'card': card, 'page_title': _('Edit card'), 'conflict': error,
            'cancel_url': reverse('card_detail', args=[card.uuid])}, status=409)
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
    return redirect('card_detail', card.uuid)


@require_POST
@login_required
def markdown_preview(request):
    return HttpResponse(render_markdown(request.POST.get('text', '')[:MAX_PREVIEW]))


@login_required
def card_versions(request, card_uuid, version_uuid=None):
    """Lists the saved descriptions, compares one of them with another, and restores it."""
    card = get_card(request, card_uuid)
    versions = get_versions(request.user, card)
    version = next((item for item in versions if item.uuid == version_uuid), None) if version_uuid else None
    if version_uuid and version is None:
        raise Http404
    can_edit = user_can(request.user, CARDS_MANAGE, card) and not (card.archived_at or card.column.archived_at)
    if version and request.method == 'POST':
        run(request, services.update_card, card, {'description': version.text}, success=_('Version restored.'))
        return redirect('card_detail', card.uuid)
    context = {
        'card': card, 'versions': versions, 'version': version, 'page_title': _('Description versions'),
        'back_url': reverse('card_detail', args=[card.uuid]),
    }
    if version:
        position = versions.index(version)
        others = [item for item in versions if item != version]
        selected = request.GET.get('compare', '')
        other = next((item for item in others if str(item.uuid) == selected), None)
        if other is None and others:
            # The previous version. The oldest one has none, so it is compared with the next.
            other = versions[position + 1] if position + 1 < len(versions) else versions[position - 1]
        older, newer = sorted([other, version], key=versions.index, reverse=True) if other else (None, version)
        context.update({
            'others': others, 'other': other, 'older': older, 'newer': newer,
            'blocks': compare(older.text if older else '', newer.text),
            'can_restore': can_edit and version.text != card.description,
        })
    return render(request, 'boards/card_versions.html', context)


def get_next(target, siblings):
    """The uuid of the item that follows another one, or None if it is the last."""
    uuids = [sibling.uuid for sibling in siblings]
    following = uuids[uuids.index(target.uuid) + 1:] if target.uuid in uuids else []
    return following[0] if following else None


def run_undo(request, card, success, service, *args, action='', **kwargs):
    """Runs the undo of a change. What automations changed in the card since then is kept, and the message says so."""
    if not run(request, service, card, *args, **kwargs):
        return
    try:
        since = parse_datetime(request.GET.get('since', ''))
    except ValueError:
        since = None
    if since and ActivityEntry.objects.filter(
            object_uuid=card.uuid, origin=ORIGIN_AUTOMATIC, created__gte=since).exists():
        success = f'{success} {_("Changes made by automations were kept.")}'
        action = action or f'{_("View history")}|{reverse("history", args=["card", card.uuid])}'
    messages.success(request, success, extra_tags=action)


def get_undo_move(card):
    """The address that moves the card back to where it is now."""
    following = get_next(card, services.active_cards(card.column))
    values = {
        'column': card.column.uuid, 'since': timezone.now().isoformat(), **({'before': following} if following else {})}
    return f'{reverse("card_move", args=[card.uuid])}?{urlencode(values)}'


@login_required
def card_move(request, card_uuid):
    """Moves a card after dragging it, or from the form that also works on phones and with the keyboard."""
    card = Card.objects.get_editable_or_404(request.user, uuid=card_uuid)
    board = card.scope_board
    if request.method == 'POST':
        is_undo = 'column' in request.GET
        values = request.GET if is_undo else request.POST
        column = Column.objects.get_accessible_or_404(request.user, uuid=parse_uuid(values.get('column')))
        placement = values.get('placement')
        position = 0 if placement == 'top' else None
        previous = card.column
        undo = get_undo_move(card)
        before = parse_uuid(values.get('before')) if values.get('before') else None
        if is_undo:
            run_undo(request, card, _('Move undone.'), services.move_card, column, before=before)
            return redirect_to_board(request, board)
        success = ''
        if column != previous:
            success = _('Card moved to %(column)s.') % {'column': column.name}
        elif placement:
            success = _('Card moved.')
        moved = run(
            request, services.move_card, card, column, position=position, before=before, success=success, action=undo)
        if not placement:
            return redirect_to_board(request, board)
        return redirect('card_detail', card.uuid) if moved else redirect('card_move', card.uuid)
    return render(request, 'boards/card_move.html', {
        'card': card, 'columns': services.active_columns(board), 'page_title': _('Move card'),
        'back_url': reverse('card_detail', args=[card.uuid]),
    })


@require_POST
@login_required
def card_reschedule(request, card_uuid):
    """Changes the dates after dragging a card in the calendar or in the timeline. Undo sends the former dates."""
    card = get_card(request, card_uuid)
    board = card.scope_board
    if 'undo' in request.GET:
        values = {name: parse_start(request.GET, name, None) for name in ('start_date', 'due_date')}
        run_undo(request, card, _('Dates restored.'), services.update_card, values)
        return redirect_to_board(request, board)
    due_date = parse_start(request.POST, 'due_date', None)
    if due_date and card.due_date:
        days = (due_date - card.due_date).days
    else:
        try:
            days = int(request.POST.get('days', ''))
        except ValueError:
            raise Http404
    if days:
        former = urlencode({
            'undo': 1, 'since': timezone.now().isoformat(),
            **{name: getattr(card, name) or '' for name in ('start_date', 'due_date')}})
        run(request, services.reschedule_card, card, request.POST.get('part', ''), days,
            success=_('Dates changed.'), action=f'{reverse("card_reschedule", args=[card.uuid])}?{former}')
    return redirect_to_board(request, board)


@login_required
def card_add(request, board_uuid):
    """The form of the views without columns. It may receive the due date of a day of the calendar."""
    board = get_board(request, board_uuid)
    require_permission(request.user, CARDS_MANAGE, board)
    form = NewCardForm(request.POST or None, columns=services.active_columns(board), initial={
        'due_date': parse_start(request.GET, 'due', None)})
    if form.is_valid():
        values = dict(form.cleaned_data)
        try:
            services.create_card(
                Actor.from_request(request), values.pop('column'), sprint=services.get_active_sprint(board), **values)
        except ValidationError as error:
            add_validation_errors(form, error)
        else:
            messages.success(request, _('Card added.'))
            return redirect_page(request, 'board_detail', board.uuid)
    return render(request, 'generic_form.html', {
        'form': form, 'page_title': _('New card'), 'closes_dialog': True, 'focus_first': True,
        'submit_label': _('Add card'), 'cancel_url': reverse('board_detail', args=[board.uuid]),
    })


@login_required
def card_decision(request, card_uuid):
    """Requests a decision with a question, or answers the one that is pending."""
    card = Card.objects.get_editable_or_404(request.user, uuid=card_uuid)
    if 'answer' in request.POST:
        text, key = request.POST['answer'].strip(), request.POST.get('decision_key', '')
        try:
            run(request, services.answer_decision, card, text, key, success=_('Decision recorded.'))
        except ConflictError as error:
            return render(request, 'boards/decision_conflict.html', {
                'page_title': _('Your answer was not recorded'), 'card': error.current, 'message': error.message,
                'former_question': request.POST.get('question', ''), 'answer': text}, status=409)
        return redirect('card_detail', card.uuid)
    form = DecisionForm(request.POST or None, instance=card)
    if form.is_valid():
        run(request, services.update_card, get_card(request, card.uuid), form.cleaned_data,
            success=_('Decision requested.') if form.cleaned_data['decision_request'] else _('Request withdrawn.'))
        return redirect('card_detail', card.uuid)
    return render(request, 'generic_form.html', {
        'form': form, 'page_title': _('Request decision'), 'focus_first': True, 'submit_label': _('Save'),
        'cancel_url': reverse('card_detail', args=[card.uuid]),
    })


@require_POST
@login_required
def card_complete(request, card_uuid):
    card = get_card(request, card_uuid)
    run(request, services.update_card, card, {'completed': request.POST.get('completed') == 'true'})
    return redirect('card_detail', card.uuid)


# Archive

def get_archivable(request, object_type, object_uuid):
    if object_type not in ARCHIVABLE:
        raise Http404
    return ARCHIVABLE[object_type].objects.get_accessible_or_404(request.user, uuid=object_uuid)


@login_required
def board_archive(request, board_uuid):
    board = get_board(request, board_uuid)
    return render(request, 'boards/archive.html', {
        'board': board, 'page_title': _('Archived items'),
        'columns': board.columns.exclude(archived_at=None).order_by('-archived_at'),
        'cards': Card.objects.filter(column__board=board).exclude(archived_at=None).select_related(
            'column').order_by('-archived_at'),
        'can_edit_columns': user_can(request.user, COLUMNS_MANAGE, board),
        'can_edit_cards': user_can(request.user, CARDS_MANAGE, board),
        'back_url': reverse('board_detail', args=[board.uuid]),
    })


@require_POST
@login_required
def item_archive(request, object_type, object_uuid):
    target = get_archivable(request, object_type, object_uuid)
    success = _('Card archived.') if object_type == 'card' else _('Column archived.')
    siblings = services.active_cards(target.column) if object_type == 'card' else services.active_columns(target.board)
    undo = urlencode({
        'undo': 1, 'since': timezone.now().isoformat(), 'before': get_next(target, siblings) or ''})
    run(request, services.archive, target, success=success,
        action=f'{reverse("item_restore", args=[object_type, object_uuid])}?{undo}')
    if object_type == 'card':
        return redirect_page(request, get_origin(request, target.scope_board))
    return redirect_to_board(request, target.scope_board)


@require_POST
@login_required
def item_restore(request, object_type, object_uuid):
    target = get_archivable(request, object_type, object_uuid)
    before = parse_uuid(request.GET['before']) if request.GET.get('before') else None
    is_card = object_type == 'card'
    action = f'{_("Open card")}|{reverse("card_detail", args=[object_uuid])}' if is_card else ''
    success = _('Card restored.') if is_card else _('Column restored.')
    run_undo(request, target, success, services.restore, before=before, action=action)
    if 'undo' in request.GET:
        return redirect(get_origin(request, target.scope_board))
    return redirect('board_archive', target.scope_board.uuid)


@login_required
def item_delete(request, object_type, object_uuid):
    target = get_archivable(request, object_type, object_uuid)
    require_permission(request.user, target.manage_permission, target)
    board = target.scope_board
    if request.method == 'POST':
        run(request, services.delete_archived, target, success=_('Card deleted.') if object_type == 'card' else _(
            'Column deleted.'))
        return redirect('board_archive', board.uuid)
    consequences = []
    if object_type == 'column' and target.cards.exists():
        cards = target.cards.count()
        consequences.append(ngettext(
            '%(count)d card will be deleted.', '%(count)d cards will be deleted.', cards) % {'count': cards})
    if object_type == 'card' and target.comments.exists():
        comments = target.comments.count()
        consequences.append(ngettext(
            '%(count)d comment will be deleted.', '%(count)d comments will be deleted.', comments,
        ) % {'count': comments})
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('Card') if object_type == 'card' else _('Column'), 'object_name': str(target),
        'consequences': consequences, 'cancel_url': reverse('board_archive', args=[board.uuid]),
    })


# Labels

@login_required
def label_manage(request, board_uuid, label_uuid=None):
    """Lists the labels of a board, with the form that adds or edits one."""
    board = get_board(request, board_uuid)
    require_permission(request.user, LABELS_MANAGE, board)
    label = Label.objects.get_editable_or_404(request.user, uuid=label_uuid, board=board) if label_uuid else None
    form = LabelForm(request.POST or None, instance=label)
    if form.is_valid():
        try:
            services.save_label(
                Actor.from_request(request), board, Label.objects.get(uuid=label.uuid) if label else None,
                **form.cleaned_data)
        except ValidationError as error:
            add_validation_errors(form, error)
        else:
            messages.success(request, _('Label saved.'))
            return redirect('label_list', board.uuid)
    return render(request, 'boards/labels.html', {
        'board': board, 'labels': board.labels.annotate(cards_total=Count('cards')).order_by('name', 'created'),
        'form': form, 'label': label, 'page_title': _('Labels'), 'back_url': reverse('board_detail', args=[board.uuid]),
    })


@login_required
def label_delete(request, label_uuid):
    label = Label.objects.get_editable_or_404(request.user, uuid=label_uuid)
    board = label.board
    if request.method == 'POST':
        run(request, services.delete_label, label, success=_('Label deleted.'))
        return redirect('label_list', board.uuid)
    cards = label.cards.count()
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('Label'), 'object_name': label.name, 'cancel_url': reverse('label_list', args=[board.uuid]),
        'consequences': [ngettext(
            'It will be removed from %(count)d card.', 'It will be removed from %(count)d cards.', cards,
        ) % {'count': cards}] if cards else [],
    })


# Checklists and comments

@require_POST
@login_required
def checklist_create(request, card_uuid):
    card = get_card(request, card_uuid)
    run(request, services.create_checklist, card, request.POST.get('title', '').strip())
    return redirect('card_detail', card.uuid)


@require_POST
@login_required
def checklist_rename(request, checklist_uuid):
    checklist = Checklist.objects.get_accessible_or_404(request.user, uuid=checklist_uuid)
    run(request, services.rename_checklist, checklist, request.POST.get('title', '').strip())
    return redirect('card_detail', checklist.card.uuid)


@login_required
def checklist_delete(request, checklist_uuid):
    checklist = Checklist.objects.get_editable_or_404(request.user, uuid=checklist_uuid)
    card = checklist.card
    if request.method == 'POST':
        run(request, services.delete_checklist, checklist, success=_('Checklist deleted.'))
        return redirect('card_detail', card.uuid)
    items = checklist.items.count()
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('Checklist'), 'object_name': checklist.title,
        'cancel_url': reverse('card_detail', args=[card.uuid]),
        'consequences': [ngettext(
            '%(count)d item will be deleted.', '%(count)d items will be deleted.', items,
        ) % {'count': items}] if items else [],
    })


@require_POST
@login_required
def item_create(request, checklist_uuid):
    checklist = Checklist.objects.get_accessible_or_404(request.user, uuid=checklist_uuid)
    run(request, services.create_checklist_item, checklist, request.POST.get('text', '').strip())
    return redirect('card_detail', checklist.card.uuid)


@require_POST
@login_required
def item_rename(request, item_uuid):
    item = ChecklistItem.objects.get_accessible_or_404(request.user, uuid=item_uuid)
    run(request, services.update_checklist_item, item, {'text': request.POST.get('text', '').strip()})
    return redirect('card_detail', item.checklist.card.uuid)


@require_POST
@login_required
def item_complete(request, item_uuid):
    item = ChecklistItem.objects.get_accessible_or_404(request.user, uuid=item_uuid)
    run(request, services.update_checklist_item, item, {'completed': request.POST.get('completed') == 'true'})
    return redirect('card_detail', item.checklist.card.uuid)


@login_required
def item_remove(request, item_uuid):
    item = ChecklistItem.objects.get_editable_or_404(request.user, uuid=item_uuid)
    card = item.checklist.card
    if request.method == 'POST':
        run(request, services.delete_checklist_item, item)
        return redirect('card_detail', card.uuid)
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('Checklist item'), 'object_name': item.text,
        'cancel_url': reverse('card_detail', args=[card.uuid]),
    })


@require_POST
@login_required
def attachment_create(request, card_uuid):
    """The page sends one file at a time and displays the message of each failure."""
    card = get_card(request, card_uuid)
    message = ''
    if 'file' in request.FILES:
        try:
            attachments.create_attachment(Actor.from_request(request), card, request.FILES['file'])
        except ValidationError as error:
            message = ' '.join(error.messages)
    else:
        message = str(attachments.get_too_large_message() if hasattr(request, 'upload_too_large')
                      else _('Select a file.'))
    return JsonResponse({'message': message}, status=422 if message else 201)


def send_attachment(attachment, path, content_type, is_download):
    """Files are never run by the browser as part of the site: only images are displayed, the others are downloaded."""
    try:
        response = FileResponse(path.open('rb'), as_attachment=is_download, filename=attachment.name)
    except FileNotFoundError:
        raise Http404
    response['Content-Type'] = content_type
    response['Content-Security-Policy'] = "default-src 'none'; sandbox"
    response['X-Content-Type-Options'] = 'nosniff'
    response['Cache-Control'] = 'private, max-age=3600'
    return response


@login_required
def attachment_download(request, attachment_uuid):
    attachment = Attachment.objects.get_accessible_or_404(request.user, uuid=attachment_uuid)
    is_download = not attachment.has_thumbnail or 'download' in request.GET
    return send_attachment(attachment, attachment.file_path, attachment.content_type, is_download)


@login_required
def attachment_thumbnail(request, attachment_uuid):
    attachment = Attachment.objects.get_accessible_or_404(request.user, uuid=attachment_uuid)
    return send_attachment(attachment, attachment.thumbnail_path, 'image/webp', False)


@login_required
def attachment_delete(request, attachment_uuid):
    attachment = Attachment.objects.get_editable_or_404(request.user, uuid=attachment_uuid)
    card = attachment.card
    if request.method == 'POST':
        run(request, attachments.delete_attachment, attachment, success=_('Attachment deleted.'))
        return redirect('card_detail', card.uuid)
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('Attachment'), 'object_name': attachment.name,
        'cancel_url': reverse('card_detail', args=[card.uuid]),
    })


@require_POST
@login_required
def comment_create(request, card_uuid):
    card = get_card(request, card_uuid)
    run(request, services.create_comment, card, request.POST.get('text', '').strip())
    return redirect('card_detail', card.uuid)


@login_required
def comment_manage(request, comment_uuid):
    comment = Comment.objects.get_editable_or_404(request.user, uuid=comment_uuid, author=request.user)
    form = CommentForm(request.POST or None, instance=comment)
    if form.is_valid():
        saved = run(request, services.update_comment, Comment.objects.get(uuid=comment.uuid), form.cleaned_data['text'],
                    success=_('Comment saved.'))
        if saved:
            return redirect('card_detail', comment.card.uuid)
    return render(request, 'generic_form.html', {
        'form': form, 'page_title': _('Edit comment'), 'cancel_url': reverse('card_detail', args=[comment.card.uuid]),
    })


@login_required
def comment_delete(request, comment_uuid):
    comment = Comment.objects.get_editable_or_404(request.user, uuid=comment_uuid)
    card = comment.card
    if request.method == 'POST':
        run(request, services.delete_comment, comment, success=_('Comment deleted.'))
        return redirect('card_detail', card.uuid)
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('Comment'), 'object_name': str(comment), 'cancel_url': reverse('card_detail', args=[card.uuid]),
    })
