"""Scrum mode: epics, sprints, the backlog and the numbers of the charts."""

from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone
from django.utils.translation import gettext as _

from activity.services import describe_fields, record
from boards.models import Board, Card, Epic, Sprint, SprintDay
from boards.services import (
    begin, check_card_relations, get_position, place, require_active, save_new, save_values, set_fields,
)
from core.permissions import BOARDS_MANAGE, CARDS_MANAGE, EPICS_MANAGE, SPRINTS_MANAGE

SPRINT_DAYS = 14
SPRINT_FIELDS = ['name', 'goal', 'start_date', 'end_date']
VELOCITY_SPRINTS = 8
Status = Sprint.Status


# Mode

@transaction.atomic
def set_functions(actor, board, values):
    """Changes the optional functions. The first time in Scrum mode, the cards of the board start a sprint."""
    begin(actor, BOARDS_MANAGE, board)
    values = dict(values)
    backlog_column = values.pop('backlog_column', None)
    starts_scrum = values.get('mode') == Board.Mode.SCRUM and not board.is_scrum and not board.sprints.exists()
    save_values(actor, board, BOARDS_MANAGE, values)
    if starts_scrum:
        cards = Card.objects.filter(column__board=board, archived_at=None, column__archived_at=None)
        for index, card in enumerate(cards.order_by('column__position', 'position')):
            Card.objects.filter(uuid=card.uuid).update(rank=index)
        if backlog_column:
            cards = cards.exclude(column=backlog_column)
        if cards.exists():
            sprint = create_sprint(actor, board, **suggest_sprint(board))
            cards.update(sprint=sprint)
            start_sprint(actor, sprint)
    return board


# Epics

@transaction.atomic
def save_epic(actor, board, epic, name, color):
    begin(actor, EPICS_MANAGE, epic or board)
    if epic:
        return save_values(actor, epic, EPICS_MANAGE, {'name': name, 'color': color})
    return save_new(actor, Epic(tenant=board.tenant, board=board, name=name, color=color), EPICS_MANAGE, [
        'name', 'color'])


@transaction.atomic
def delete_epic(actor, epic):
    """Its cards are kept without an epic."""
    begin(actor, EPICS_MANAGE, epic)
    record(actor, 'deleted', epic, EPICS_MANAGE, describe_fields(epic, ['name', 'color'], 'before'))
    epic.delete()


def get_epics(board):
    return board.epics.annotate(
        cards_total=Count('cards', filter=Q(cards__archived_at=None)),
        cards_completed=Count('cards', filter=Q(cards__archived_at=None, cards__completed=True)),
        points_total=Sum('cards__points', filter=Q(cards__archived_at=None), default=0),
        points_completed=Sum('cards__points', filter=Q(cards__archived_at=None, cards__completed=True), default=0),
    ).order_by('name', 'created')


# Sprints

def suggest_sprint(board):
    """The next number, right after the last sprint."""
    last = board.sprints.order_by('end_date').last()
    today = timezone.localdate()
    start = max(today, last.end_date + timedelta(days=1)) if last else today
    return {
        'name': _('Sprint %(number)d') % {'number': board.sprints.count() + 1}, 'start_date': start,
        'end_date': start + timedelta(days=SPRINT_DAYS - 1)}


def require_scrum(board):
    if not board.is_scrum:
        raise ValidationError(_('This board is not in Scrum mode.'))


@transaction.atomic
def create_sprint(actor, board, name, start_date, end_date, goal=''):
    begin(actor, SPRINTS_MANAGE, board)
    require_scrum(board)
    sprint = Sprint(
        tenant=board.tenant, board=board, name=name, goal=goal, start_date=start_date, end_date=end_date)
    return save_new(actor, sprint, SPRINTS_MANAGE, SPRINT_FIELDS)


@transaction.atomic
def update_sprint(actor, sprint, values):
    begin(actor, SPRINTS_MANAGE, sprint)
    if sprint.status == Status.COMPLETED:
        raise ValidationError(_('This sprint is already completed.'))
    return save_values(actor, sprint, SPRINTS_MANAGE, values)


@transaction.atomic
def delete_sprint(actor, sprint):
    """Only a planned one. Its cards return to the backlog."""
    begin(actor, SPRINTS_MANAGE, sprint)
    if sprint.status != Status.PLANNED:
        raise ValidationError(_('Only planned sprints can be deleted.'))
    record(actor, 'deleted', sprint, SPRINTS_MANAGE, describe_fields(sprint, SPRINT_FIELDS, 'before'))
    sprint.delete()


def measure(sprint):
    """The work of a sprint now. Archived cards do not count."""
    numbers = sprint.cards.filter(archived_at=None).aggregate(
        all_points=Sum('points', default=0), cards=Count('pk'),
        points_completed=Sum('points', filter=Q(completed=True), default=0),
        cards_completed=Count('pk', filter=Q(completed=True)))
    return {'points': numbers.pop('all_points'), **numbers}


@transaction.atomic
def start_sprint(actor, sprint):
    begin(actor, SPRINTS_MANAGE, sprint)
    require_scrum(sprint.board)
    if sprint.status != Status.PLANNED:
        raise ValidationError(_('This sprint was already started.'))
    numbers = measure(sprint)
    sprint.status = Status.ACTIVE
    sprint.points_planned, sprint.cards_planned = numbers['points'], numbers['cards']
    sprint.full_clean()
    sprint.save()
    record(actor, 'started', sprint, SPRINTS_MANAGE)
    save_sprint_day(sprint)
    return sprint


@transaction.atomic
def complete_sprint(actor, sprint, target=None):
    """Completed cards stay in the sprint. The others go to a planned sprint, or to the backlog."""
    begin(actor, SPRINTS_MANAGE, sprint)
    if sprint.status != Status.ACTIVE:
        raise ValidationError(_('This sprint is not active.'))
    if target and (target.board != sprint.board or target.status != Status.PLANNED):
        raise ValidationError(_('Select a planned sprint of this board.'))
    save_sprint_day(sprint)
    numbers = measure(sprint)
    for card in sprint.cards.filter(completed=False):
        changes = set_fields(card, {'sprint': target})
        card.version += 1
        card.save()
        record(actor, 'updated', card, CARDS_MANAGE, changes)
    sprint.status = Status.COMPLETED
    sprint.completed_at = timezone.now()
    sprint.points_completed, sprint.cards_completed = numbers['points_completed'], numbers['cards_completed']
    sprint.save()
    record(actor, 'completed', sprint, SPRINTS_MANAGE)
    return sprint


# Backlog

def get_plan_cards(board, sprint=None):
    """The cards of a sprint or of the backlog, in order of priority.

    A card reopened after its sprint was completed is in the backlog again.
    """
    cards = Card.objects.filter(column__board=board, archived_at=None, column__archived_at=None)
    if sprint:
        cards = cards.filter(sprint=sprint)
    else:
        cards = cards.filter(Q(sprint=None) | Q(sprint__status=Status.COMPLETED, completed=False))
    return cards.order_by('rank', 'created')


@transaction.atomic
def plan_card(actor, card, sprint, position=None, before=None):
    """Moves a card to a sprint, or to the backlog, and sets its priority."""
    begin(actor, CARDS_MANAGE, card)
    require_active(card)
    board = card.scope_board
    require_scrum(board)
    check_card_relations(actor, board, {'sprint': sprint})
    siblings = list(get_plan_cards(board, sprint))
    previous = [sibling.uuid for sibling in siblings]
    position = get_position(siblings, card, position, before)
    changes = set_fields(card, {'sprint': sprint})
    if changes:
        card.version += 1
        card.save()
    place(card, siblings, position, 'rank')
    if changes:
        record(actor, 'updated', card, CARDS_MANAGE, changes)
    elif previous != list(get_plan_cards(board, sprint).values_list('uuid', flat=True)):
        record(actor, 'reordered', card, CARDS_MANAGE)
    card.refresh_from_db()
    return card


# Charts

def save_sprint_day(sprint):
    numbers = measure(sprint)
    SprintDay.objects.update_or_create(sprint=sprint, date=timezone.localdate(), defaults={
        'points': numbers['points'] - numbers['points_completed'],
        'cards': numbers['cards'] - numbers['cards_completed']})


def save_sprint_days():
    """Called by the background process. The last record of each day remains."""
    for sprint in Sprint.objects.filter(status=Status.ACTIVE, board__mode=Board.Mode.SCRUM):
        save_sprint_day(sprint)


def get_unit(sprint):
    """Teams that do not estimate have a chart of cards."""
    has_points = sprint.points_planned or sprint.cards.exclude(points=None).exists()
    return 'points' if has_points else 'cards'


def get_burndown(sprint):
    """The work left on each day. Days without a record repeat the previous one."""
    unit = get_unit(sprint)
    saved = {day.date: getattr(day, unit) for day in sprint.days.all()}
    today = timezone.localdate()
    if sprint.status == Status.ACTIVE:
        numbers = measure(sprint)
        saved[today] = numbers[unit] - numbers[f'{unit}_completed']
    last = max(saved, default=sprint.start_date)
    planned = getattr(sprint, f'{unit}_planned')
    current, days, date = planned, [], sprint.start_date
    while date <= max(sprint.end_date, last) and len(days) < 120:
        current = saved.get(date, current)
        days.append({'date': date, 'remaining': current if date <= last else None})
        date += timedelta(days=1)
    length = max((sprint.end_date - sprint.start_date).days, 1)
    for index, day in enumerate(days):
        day['ideal'] = max(planned * (1 - index / length), 0)
    return {'unit': unit, 'days': days}


def get_velocity(board):
    """The last completed sprints, from the oldest to the newest."""
    return list(board.sprints.filter(status=Status.COMPLETED).order_by('-completed_at')[:VELOCITY_SPRINTS])[::-1]
