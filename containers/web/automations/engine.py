"""Runs the automations. The actions use the same service functions as people, so the rules and the history are equal."""

import logging
from datetime import datetime, time, timedelta

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from accounts import emails
from activity.services import record, set_fields
from automations.catalog import ACTIONS, VARIABLES, WEEKDAYS
from automations.models import Automation, AutomationRun, DueRun
from boards import services
from boards.models import Card, ChecklistItem, Column, Label
from core.actor import ORIGIN_AUTOMATIC, Actor
from core.permissions import AUTOMATIONS_MANAGE
from notifications.services import notify_automation
from tenancy.services import get_board_users, get_members

logger = logging.getLogger(__name__)

MAX_CARDS = 200
MAX_PREVIEWED = 20
MAX_RUNS_KEPT = 50
MAX_FAILURES = 3
# An automation that could not run on time, for example during an update of the server, still runs within this period.
DUE_TOLERANCE = timedelta(days=1)


def find_cards(automation, card=None):
    """The active cards that meet the conditions, or only the given one. The author of the change is verified separately."""
    conditions = automation.conditions
    today = timezone.now().astimezone(automation.zone).date()
    cards = Card.objects.filter(column__board=automation.board)
    # Archiving also starts rules, so the card of a rule may be archived.
    cards = cards.filter(uuid=card.uuid) if card else cards.filter(archived_at=None, column__archived_at=None)
    if 'column' in conditions:
        cards = cards.filter(column__uuid=conditions['column'])
    if 'label' in conditions:
        cards = cards.filter(labels__uuid=conditions['label'])
    if 'assignee' in conditions:
        cards = (cards.filter(assignees=None) if conditions['assignee'] == 'none'
                 else cards.filter(assignees__uuid=conditions['assignee']))
    if 'status' in conditions:
        cards = cards.filter(completed=conditions['status'] == 'completed')
    if 'title' in conditions:
        cards = cards.filter(title__icontains=conditions['title'])
    due = conditions.get('due')
    if due == 'overdue':
        cards = cards.filter(due_date__lt=today)
    elif due == 'today':
        cards = cards.filter(due_date=today)
    elif due == 'week':
        cards = cards.filter(due_date__range=(today, today + timedelta(days=7)))
    elif due == 'any':
        cards = cards.exclude(due_date=None)
    elif due == 'none':
        cards = cards.filter(due_date=None)
    return cards.order_by('column__position', 'position', 'created')


def preview(automation):
    """What the automation would change now, without changing anything. It may not be saved yet."""
    cards = find_cards(automation)
    if automation.type == Automation.Type.DUE:
        cards = cards.filter(completed=False).exclude(due_date=None)
    cards = cards.distinct()
    for_all = automation.type in (Automation.Type.SCHEDULE, Automation.Type.BOARD_BUTTON)
    columns = []
    for values in automation.actions if for_all else []:
        if values['type'] in ('move_cards', 'archive_cards'):
            column = Column.objects.filter(board=automation.board, uuid=values['column'], archived_at=None).first()
            if column:
                columns.append({
                    'column': column, 'action': ACTIONS[values['type']].label,
                    'total': min(len(services.displayed_cards(column)), MAX_CARDS)})
    uses_matches = not for_all or any(
        ACTIONS[values['type']].has_card or values['type'] == 'email_report' for values in automation.actions)
    total = cards.count() if uses_matches else 0
    return {
        'for_all': for_all, 'uses_matches': uses_matches, 'total': total, 'columns': columns,
        'cards': cards.select_related('column')[:MAX_PREVIEWED] if uses_matches else [],
        'hidden': max(total - MAX_PREVIEWED, 0), 'limit': MAX_CARDS if for_all and total > MAX_CARDS else None,
    }


def meets_author(automation, starter):
    author = automation.conditions.get('author')
    if not author:
        return True
    if starter is None:
        return False
    if author in ('person', 'assistant'):
        return starter.is_assistant == (author == 'assistant')
    return str(starter.uuid) == author


class Execution:
    """One run of an automation. Every action is a method with the name of the catalog."""

    def __init__(self, automation, starter, card):
        self.automation = automation
        self.board = automation.board
        self.starter = starter
        self.card = card
        self.now = timezone.now().astimezone(automation.zone)
        self.actor = Actor(
            user=None, origin=ORIGIN_AUTOMATIC, automation=automation, starter=starter)

    def run(self):
        """Returns whether there was anything to change."""
        uses_matches = any(ACTIONS[action['type']].has_card or action['type'] == 'email_report'
                           for action in self.automation.actions)
        cards = []
        if self.card:
            if not find_cards(self.automation, self.card).exists():
                return False
            cards = [self.card]
        elif uses_matches:
            cards = list(find_cards(self.automation).distinct()[:MAX_CARDS])
        changed = False
        for values in self.automation.actions:
            option = ACTIONS[values['type']]
            action = getattr(self, values['type'])
            if option.has_card:
                for card in cards:
                    action(Card.objects.get(uuid=card.uuid), values)
                    changed = True
            elif values['type'] == 'email_report':
                changed = self.email_report(cards, values) or changed
            else:
                action(values)
                changed = True
        return changed

    # Values

    def get_column(self, uuid):
        column = Column.objects.filter(board=self.board, uuid=uuid, archived_at=None).first()
        if column is None:
            raise ValidationError(_('A column used by this automation is no longer available.'))
        return column

    def get_label(self, uuid):
        label = Label.objects.filter(board=self.board, uuid=uuid).first()
        if label is None:
            raise ValidationError(_('A label used by this automation no longer exists.'))
        return label

    def get_users(self, member):
        if member == 'starter':
            return [self.starter] if self.starter else []
        found = [user for user in get_board_users(self.board) if str(user.uuid) == member]
        if not found:
            raise ValidationError(_('A member used by this automation no longer has access to the board.'))
        return found

    def get_recipients(self, recipient):
        """Only people: assistants do not receive notifications or emails."""
        if recipient == 'everyone':
            users = get_board_users(self.board)
        elif recipient == 'assignees':
            users = self.card.assignees.all() if self.card else []
        else:
            users = self.get_users(recipient)
        return [user for user in users if not user.is_assistant]

    def get_date(self, values):
        if values['day'] == 'days':
            return self.now.date() + timedelta(days=values.get('number', 0))
        days = (WEEKDAYS.index(values['day']) - self.now.weekday()) % 7 or 7
        return self.now.date() + timedelta(days=days)

    def fill(self, text, card=None):
        """Replaces the variables. Anything else between braces is kept."""
        card = card or self.card
        values = {
            'date': date_format(self.now, 'SHORT_DATE_FORMAT'), 'time': date_format(self.now, 'TIME_FORMAT'),
            'weekday': date_format(self.now, 'l'), 'month': date_format(self.now, 'F'), 'year': str(self.now.year),
            'member': str(self.starter or ''), 'card': card.title if card else '',
            'column': card.column.name if card else '', 'board': self.board.name,
            'due_date': date_format(card.due_date, 'SHORT_DATE_FORMAT') if card and card.due_date else '',
        }
        parts = text.split('{')
        filled = parts[0]
        for part in parts[1:]:
            name, closing, rest = part.partition('}')
            filled += values[name] + rest if closing and name in VARIABLES else '{' + part
        return filled

    # Actions on a card

    def update(self, card, **values):
        services.update_card(self.actor, card, values)

    def move_card(self, card, values):
        services.move_card(
            self.actor, card, self.get_column(values['column']), 0 if values.get('position') == 'top' else None)

    def complete_card(self, card, values):
        self.update(card, completed=True)

    def reopen_card(self, card, values):
        self.update(card, completed=False)

    def archive_card(self, card, values):
        services.archive(self.actor, card)

    def set_title(self, card, values):
        self.update(card, title=self.fill(values['title'], card)[:250])

    def set_description(self, card, values):
        self.update(card, description=self.fill(values.get('text', ''), card))

    def add_label(self, card, values):
        self.update(card, labels=[*card.labels.all(), self.get_label(values['label'])])

    def remove_label(self, card, values):
        kept = [label for label in card.labels.all() if str(label.uuid) != values['label']] if 'label' in values else []
        self.update(card, labels=kept)

    def assign(self, card, values):
        self.update(card, assignees=[*card.assignees.all(), *self.get_users(values['member'])])

    def unassign(self, card, values):
        removed = self.get_users(values['member']) if 'member' in values else card.assignees.all()
        self.update(card, assignees=[user for user in card.assignees.all() if user not in removed])

    def set_due(self, card, values):
        due_date = self.get_date(values)
        start_date = card.start_date if card.start_date and card.start_date <= due_date else None
        self.update(card, due_date=due_date, start_date=start_date)

    def shift_due(self, card, values):
        if card.due_date:
            self.update(card, due_date=card.due_date + timedelta(days=values['number']))

    def remove_due(self, card, values):
        self.update(card, due_date=None)

    def set_start(self, card, values):
        self.update(card, start_date=self.get_date(values))

    def add_checklist(self, card, values):
        checklist = services.create_checklist(self.actor, card, self.fill(values['title'], card)[:100])
        for text in values.get('items', '').splitlines():
            if text.strip():
                services.create_checklist_item(self.actor, checklist, self.fill(text.strip(), card)[:250])

    def set_items(self, card, completed):
        for item in ChecklistItem.objects.filter(checklist__card=card, completed=not completed):
            services.update_checklist_item(self.actor, item, {'completed': completed})

    def complete_items(self, card, values):
        self.set_items(card, True)

    def reopen_items(self, card, values):
        self.set_items(card, False)

    def remove_checklist(self, card, values):
        for checklist in card.checklists.filter(title__iexact=values['title']):
            services.delete_checklist(self.actor, checklist)

    def comment(self, card, values):
        services.create_comment(self.actor, card, self.fill(values['text'], card))

    # Actions on the board

    def create_card(self, values):
        services.create_card(
            self.actor, self.get_column(values['column']), self.fill(values['title'])[:250],
            description=self.fill(values.get('text', '')), sprint=services.get_active_sprint(self.board))

    def notify(self, values):
        notify_automation(
            self.get_recipients(values['recipient']), self.board, self.card,
            f'{self.automation.name}: {self.fill(values["text"])}')

    def sort_column(self, values):
        column = self.get_column(values['column'])
        services.sort_cards(self.actor, column, {
            'due_date': lambda card: (card.due_date is None, card.due_date or datetime.max.date(), card.position),
            'title': lambda card: card.title.lower(), 'newest': lambda card: -card.created.timestamp(),
            'oldest': lambda card: card.created,
        }[values['sort']])

    def move_cards(self, values):
        target = self.get_column(values['target'])
        for card in services.displayed_cards(self.get_column(values['column']))[:MAX_CARDS]:
            services.move_card(self.actor, card, target)

    def archive_cards(self, values):
        for card in services.displayed_cards(self.get_column(values['column']))[:MAX_CARDS]:
            services.archive(self.actor, card)

    def email_report(self, cards, values):
        if not settings.EMAILS_ENABLED:
            raise ValidationError(_('Emails are not configured on this server.'))
        if not cards:
            return False
        items = [{
            'text': card.title, 'url': settings.SITE_URL + reverse('card_detail', args=[card.uuid]),
            'detail': ' | '.join(filter(None, [
                card.column.name, date_format(card.due_date, 'SHORT_DATE_FORMAT') if card.due_date else ''])),
        } for card in cards]
        for user in self.get_recipients(values['recipient']):
            if user.email_verified_at:
                with emails.use_language_of(user):
                    emails.send(
                        'automation report', user, user.email, self.automation.name,
                        [_('Report of the board %(board)s.') % {'board': self.board.name}], _('Open board'),
                        settings.SITE_URL + reverse('board_detail', args=[self.board.uuid]),
                        sections=[{'title': _('Cards'), 'items_list': items}])
        return True


def run(automation, starter=None, card=None):
    """Runs an automation and saves the result. If an action fails, the changes of this run are undone."""
    if not meets_author(automation, starter):
        return None
    if card:
        card = Card.objects.filter(uuid=card.uuid).first()
        if card is None:
            return None
    status, error = AutomationRun.Status.COMPLETED, ''
    with translation.override(automation.language or settings.LANGUAGE_CODE), timezone.override(automation.zone):
        try:
            with transaction.atomic():
                if not Execution(automation, starter, card).run():
                    status = AutomationRun.Status.SKIPPED
        except ValidationError as raised:
            status, error = AutomationRun.Status.FAILED, ' '.join(raised.messages)
        except (Http404, PermissionDenied):
            status, error = AutomationRun.Status.FAILED, _('An item used by this automation is no longer available.')
        except Exception:
            logger.exception('An automation failed.')
            status, error = AutomationRun.Status.FAILED, _('Unexpected error.')
    # Rules start often, so the ones whose conditions are not met leave no record.
    if status == AutomationRun.Status.SKIPPED and automation.type == Automation.Type.RULE:
        return None
    return save_result(automation, status, error, starter, card)


@transaction.atomic
def save_result(automation, status, error, starter, card):
    saved = AutomationRun.objects.create(
        automation=automation, status=status, error=error, started_by_name=str(starter or ''),
        card_name=card.title if card else '')
    old = automation.runs.values_list('pk', flat=True)[MAX_RUNS_KEPT:]
    AutomationRun.objects.filter(pk__in=list(old)).delete()
    failures = automation.failures + 1 if status == AutomationRun.Status.FAILED else 0
    if failures != automation.failures:
        Automation.objects.filter(uuid=automation.uuid).update(failures=failures)
        automation.failures = failures
    if failures >= MAX_FAILURES:
        disable(automation)
    return saved


def disable(automation):
    changes = set_fields(automation, {'is_enabled': False})
    if not changes:
        return
    automation.save()
    actor = Actor(user=None, origin=ORIGIN_AUTOMATIC, automation=automation)
    record(actor, 'updated', automation, AUTOMATIONS_MANAGE, changes)
    administrators = [
        member['user'] for member in get_members(automation.board)
        if (member.get('is_owner') or member['role'] == 'admin') and not member['user'].is_assistant]
    for user in administrators:
        with emails.use_language_of(user):
            notify_automation([user], automation.board, None, _(
                'The automation "%(name)s" was disabled after %(count)d consecutive failures.') % {
                    'name': automation.name, 'count': MAX_FAILURES})


# Started by the background process

def get_next_run(trigger, after):
    """The first moment after another one, in the same time zone."""
    hour, minute = map(int, trigger['time'].split(':'))
    for days in range(0, 63):
        day = after.date() + timedelta(days=days)
        last_day = (day.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        if trigger['every'] == 'workday' and day.weekday() > 4:
            continue
        if trigger['every'] == 'week' and day.weekday() != WEEKDAYS.index(trigger['weekday']):
            continue
        # A month without that day uses its last day.
        if trigger['every'] == 'month' and day.day != min(trigger['month_day'], last_day.day):
            continue
        moment = datetime.combine(day, time(hour, minute), tzinfo=after.tzinfo)
        if moment > after:
            return moment
    raise ValueError('The schedule has no next run.')


def run_scheduled():
    now = timezone.now()
    for automation in Automation.objects.filter(
            type=Automation.Type.SCHEDULE, is_enabled=True, next_run_at__lte=now).select_related('board'):
        # Saved before running, so a failure does not repeat it every minute.
        automation.next_run_at = get_next_run(automation.trigger, now.astimezone(automation.zone))
        automation.save()
        run(automation)


def get_due_moment(trigger, due_date, zone):
    days = {'before': -1, 'on': 0, 'after': 1}[trigger['when']] * trigger.get('number', 0)
    hour, minute = map(int, trigger['time'].split(':'))
    return datetime.combine(due_date + timedelta(days=days), time(hour, minute), tzinfo=zone)


def run_due():
    """Cards that are not completed, when the configured moment before or after the due date arrives."""
    now = timezone.now()
    for automation in Automation.objects.filter(
            type=Automation.Type.DUE, is_enabled=True).select_related('board'):
        cards = find_cards(automation).filter(completed=False).exclude(due_date=None)
        offset = {'before': 1, 'on': 0, 'after': -1}[automation.trigger['when']] * automation.trigger.get('number', 0)
        center = now.date() + timedelta(days=offset)
        for card in cards.filter(due_date__range=(center - timedelta(days=3), center + timedelta(days=3))).distinct():
            moment = get_due_moment(automation.trigger, card.due_date, automation.zone)
            if not max(now - DUE_TOLERANCE, automation.active_since) <= moment <= now:
                continue
            is_new = DueRun.objects.get_or_create(automation=automation, card=card, due_date=card.due_date)[1]
            if is_new and automation.is_enabled:
                run(automation, card=card)
