from datetime import date, datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.messages import get_messages
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from activity.models import ActivityEntry
from automations import services as automations
from automations.catalog import ACTIONS, TRIGGERS
from automations.engine import Execution, get_next_run, preview, run_due, run_scheduled
from automations.models import Automation, AutomationRun
from automations.suggestions import get_suggestions
from boards import services
from boards.models import Card
from core.actor import Actor
from core.testing import BoardTestCase
from notifications.models import Notification

ZONE = ZoneInfo('America/Sao_Paulo')


class AutomationTestCase(BoardTestCase):
    def setUp(self):
        self.actor = Actor(self.ana)

    def create(self, type='rule', trigger=None, actions=(), conditions=None, **values):
        return automations.create_automation(
            self.actor, values.pop('board', self.board), type, values.pop('name', 'Test'), trigger or {},
            conditions or {}, list(actions), **values)

    def get_card(self):
        return Card.objects.get(uuid=self.card.uuid)

    def change(self, function, *args, actor=None, **values):
        with self.captureOnCommitCallbacks(execute=True):
            return function(actor or self.actor, *args, **values)

    def move(self, column=None, **values):
        return self.change(services.move_card, self.get_card(), column or self.done, **values)


class RuleTests(AutomationTestCase):
    def test_entering_a_column_completes_the_card(self):
        self.create(trigger={'type': 'column_entered', 'column': str(self.done.uuid)}, actions=[
            {'type': 'complete_card'}])
        self.move()
        self.assertTrue(self.get_card().completed)
        entry = ActivityEntry.objects.filter(object_uuid=self.card.uuid, action='updated').first()
        self.assertEqual((entry.user, entry.user_name, entry.origin, entry.started_by_name),
                         (None, 'Automation: Test', 'automatic', 'ana'))

    def test_other_columns_and_disabled_rules_do_nothing(self):
        rule = self.create(trigger={'type': 'column_entered', 'column': str(self.todo.uuid)}, actions=[
            {'type': 'complete_card'}])
        self.move()
        automations.update_automation(self.actor, rule, {'is_enabled': False})
        self.move(self.todo)
        self.assertFalse(self.get_card().completed)

    def test_automations_do_not_start_others(self):
        self.create(trigger={'type': 'card_completed'}, actions=[{'type': 'reopen_card'}])
        self.create(trigger={'type': 'card_reopened'}, actions=[{'type': 'complete_card'}])
        self.change(services.update_card, self.get_card(), {'completed': True})
        self.assertFalse(self.get_card().completed)
        self.assertEqual(AutomationRun.objects.count(), 1)

    def test_failure_undoes_the_run_but_not_the_change(self):
        rule = self.create(trigger={'type': 'column_entered'}, actions=[
            {'type': 'complete_card'}, {'type': 'add_label', 'label': str(self.card.uuid)}])
        self.move()
        card = self.get_card()
        self.assertEqual((card.column, card.completed), (self.done, False))
        self.assertEqual(rule.runs.get().status, 'failed')

    def test_consecutive_failures_disable_and_notify(self):
        rule = self.create(trigger={'type': 'column_entered'}, actions=[
            {'type': 'add_label', 'label': str(self.card.uuid)}])
        for column in (self.done, self.todo, self.done, self.todo):
            self.move(column)
        rule.refresh_from_db()
        self.assertFalse(rule.is_enabled)
        self.assertEqual(rule.runs.count(), 3)
        self.assertEqual(Notification.objects.get(user=self.ana).kind, 'automation')

    def test_conditions(self):
        label = str(self.label.uuid)
        cases = [
            ({'label': label}, True), ({'assignee': 'none'}, True), ({'assignee': str(self.ana.uuid)}, False),
            ({'due': 'none'}, True), ({'due': 'week'}, False), ({'status': 'completed'}, False),
            ({'title': 'TEXTS'}, True), ({'title': 'other'}, False), ({'author': 'person'}, True),
            ({'author': 'assistant'}, False), ({'author': str(self.ana.uuid)}, True),
            ({'author': str(self.bruno.uuid)}, False), ({'column': str(self.todo.uuid)}, False),
        ]
        for conditions, is_expected in cases:
            with self.subTest(conditions=conditions):
                rule = self.create(trigger={'type': 'column_entered', 'column': str(self.done.uuid)}, actions=[
                    {'type': 'comment', 'text': 'x'}], conditions=conditions)
                self.move()
                self.assertEqual(rule.runs.exists(), is_expected)
                automations.delete_automation(self.actor, rule)
                self.move(self.todo)

    def test_every_trigger(self):
        label, member = [self.label], [self.ana]
        changes = {
            'card_created': lambda: self.change(services.create_card, self.todo, 'New'),
            'column_entered': self.move, 'column_left': lambda: self.move(self.todo),
            'card_completed': lambda: self.update(completed=True),
            'card_reopened': lambda: self.update(completed=False),
            'card_archived': lambda: self.change(services.archive, self.get_card()),
            'card_restored': lambda: self.change(services.restore, self.get_card()),
            'card_edited': lambda: self.update(title='Other'),
            'label_removed': lambda: self.update(labels=[]), 'label_added': lambda: self.update(labels=label),
            'assignee_added': lambda: self.update(assignees=member),
            'assignee_removed': lambda: self.update(assignees=[]),
            'due_set': lambda: self.update(due_date=date(2030, 1, 1)),
            'due_removed': lambda: self.update(due_date=None),
            'item_completed': lambda: self.complete_item(), 'checklist_completed': lambda: self.complete_item(),
            'checklists_completed': lambda: self.complete_item(),
            'comment_added': lambda: self.change(services.create_comment, self.get_card(), 'Hi'),
            'mentioned': lambda: self.change(services.create_comment, self.get_card(), 'Hi @ana'),
            'column_created': lambda: self.change(services.create_column, self.board, 'New'),
            'column_over': self.move,
        }
        self.assertEqual(set(changes), set(TRIGGERS))
        for name, change in changes.items():
            with self.subTest(trigger=name):
                trigger = {'type': name}
                if name == 'column_over':
                    self.move(self.todo)
                    trigger.update(column=str(self.done.uuid), number=0)
                rule = self.create(trigger=trigger, actions=[
                    {'type': 'create_card', 'column': str(self.todo.uuid), 'title': name}])
                change()
                self.assertEqual(rule.runs.count(), 1)
                self.assertEqual(rule.runs.get().error, '')
                automations.delete_automation(self.actor, rule)

    def update(self, **values):
        self.change(services.update_card, self.get_card(), values)

    def complete_item(self):
        self.item.refresh_from_db()
        services.update_checklist_item(self.actor, self.item, {'completed': False})
        self.change(services.update_checklist_item, self.item, {'completed': True})


class ActionTests(AutomationTestCase):
    def run_actions(self, *actions, **values):
        button = self.create('card_button', actions=actions, **values)
        with self.captureOnCommitCallbacks(execute=True):
            result = automations.start(self.actor, button, self.get_card())
        self.assertEqual(result.error, '')
        return self.get_card()

    def test_all_actions_exist(self):
        self.assertEqual([name for name in ACTIONS if not callable(getattr(Execution, name, None))], [])

    def test_card_actions(self):
        card = self.run_actions(
            {'type': 'set_title', 'title': '{board}: {card} {unknown}'}, {'type': 'set_description', 'text': '{member}'},
            {'type': 'remove_label'}, {'type': 'assign', 'member': 'starter'}, {'type': 'set_due', 'day': 'days', 'number': 2},
            {'type': 'shift_due', 'number': 3}, {'type': 'set_start', 'day': 'days'},
            {'type': 'add_checklist', 'title': 'Steps', 'items': 'One\n\nTwo'}, {'type': 'complete_items'},
            {'type': 'remove_checklist', 'title': 'pages'}, {'type': 'comment', 'text': 'Done'},
            {'type': 'complete_card'}, {'type': 'move_card', 'column': str(self.done.uuid), 'position': 'top'})
        today = timezone.now().astimezone(ZONE).date()
        self.assertEqual((card.title, card.description), ('Website: Write the texts {unknown}', 'ana'))
        self.assertEqual((card.due_date, card.start_date), (today + timedelta(days=5), today))
        self.assertEqual((list(card.labels.all()), list(card.assignees.all())), ([], [self.ana]))
        self.assertEqual([item.completed for item in card.checklists.get().items.all()], [True, True])
        self.assertEqual((card.completed, card.column), (True, self.done))
        comment = card.comments.last()
        self.assertEqual((comment.author, comment.author_name), (None, 'Automation: Test'))

    def test_reverse_actions(self):
        card = self.run_actions(
            {'type': 'reopen_items'}, {'type': 'reopen_card'}, {'type': 'set_due', 'day': 'monday'},
            {'type': 'remove_due'}, {'type': 'assign', 'member': 'starter'}, {'type': 'unassign'},
            {'type': 'add_label', 'label': str(self.label.uuid)}, {'type': 'archive_card'})
        self.assertIsNone(card.due_date)
        self.assertIsNotNone(card.archived_at)
        self.assertFalse(card.assignees.exists())

    def test_column_actions(self):
        services.create_card(self.actor, self.todo, 'A first')
        board_button = self.create('board_button', actions=[
            {'type': 'sort_column', 'column': str(self.todo.uuid), 'sort': 'title'}])
        automations.start(self.actor, board_button)
        self.assertEqual([card.title for card in services.active_cards(self.todo)], ['A first', 'Write the texts'])
        board_button = self.create('board_button', actions=[
            {'type': 'move_cards', 'column': str(self.todo.uuid), 'target': str(self.done.uuid)},
            {'type': 'archive_cards', 'column': str(self.done.uuid)}])
        automations.start(self.actor, board_button)
        self.assertEqual(Card.objects.filter(column=self.done).exclude(archived_at=None).count(), 2)

    def test_notify_only_people_of_the_board(self):
        self.share(self.board, self.bruno, 'read_only')
        self.create_assistant(scope=self.board)
        self.run_actions({'type': 'notify', 'recipient': 'everyone', 'text': 'Look'})
        found = Notification.objects.filter(kind='automation')
        self.assertEqual({item.user for item in found}, {self.ana, self.bruno})
        self.assertEqual(found.first().message, 'Test: Look')

    @override_settings(EMAILS_ENABLED=True)
    def test_report(self):
        self.ana.email_verified_at = timezone.now()
        self.ana.save()
        with patch('accounts.emails.Thread') as thread:
            self.run_actions({'type': 'email_report', 'recipient': 'starter'})
        message = thread.call_args.kwargs['args'][0]
        self.assertIn('Write the texts', message.body)
        self.assertEqual(len(mail.outbox), 0)


class ScheduleTests(AutomationTestCase):
    def test_next_run(self):
        def find(moment, **trigger):
            return get_next_run({'time': '09:00', **trigger}, moment.replace(tzinfo=ZONE)).strftime('%Y-%m-%d %H:%M')
        friday = datetime(2026, 1, 30, 10)
        self.assertEqual(find(friday, every='day'), '2026-01-31 09:00')
        self.assertEqual(find(friday, every='workday'), '2026-02-02 09:00')
        self.assertEqual(find(friday, every='week', weekday='friday'), '2026-02-06 09:00')
        self.assertEqual(find(friday, every='month', month_day=31), '2026-01-31 09:00')
        self.assertEqual(find(datetime(2026, 2, 1), every='month', month_day=31), '2026-02-28 09:00')

    def test_runs_once_for_the_matching_cards(self):
        services.create_card(self.actor, self.todo, 'Other', completed=True)
        automation = self.create('schedule', {'every': 'day', 'time': '09:00'}, [
            {'type': 'archive_card'}], {'status': 'completed'})
        run_scheduled()
        self.assertFalse(automation.runs.exists())
        Automation.objects.update(next_run_at=timezone.now() - timedelta(minutes=1))
        run_scheduled()
        run_scheduled()
        self.assertEqual(automation.runs.count(), 1)
        self.assertEqual(Card.objects.exclude(archived_at=None).get().title, 'Other')

    def test_due_date_runs_once(self):
        now = timezone.now().astimezone(ZONE)
        trigger = {'when': 'before', 'number': 2, 'time': f'{now:%H:%M}'}
        automation = self.create('due', trigger, [{'type': 'comment', 'text': 'Soon'}])
        Card.objects.filter(uuid=self.card.uuid).update(due_date=now.date() + timedelta(days=2))
        run_due()
        self.assertFalse(automation.runs.exists())
        Automation.objects.update(active_since=now - timedelta(days=5))
        run_due()
        run_due()
        self.assertEqual(automation.runs.count(), 1)

    def test_old_due_dates_are_ignored(self):
        automation = self.create('due', {'when': 'on', 'time': '00:00'}, [{'type': 'comment', 'text': 'Soon'}])
        Automation.objects.update(active_since=timezone.now() - timedelta(days=30))
        Card.objects.filter(uuid=self.card.uuid).update(due_date=timezone.localdate() - timedelta(days=3))
        run_due()
        self.assertFalse(automation.runs.exists())


class PageTests(AutomationTestCase):
    def post_rule(self, **values):
        return self.client.post(reverse('automation_create', args=[self.board.uuid, 'rule']), {
            'name': 'Finish', 'trigger-type': 'column_entered', 'trigger-column': str(self.done.uuid),
            'actions-TOTAL_FORMS': 2, 'actions-INITIAL_FORMS': 0, 'actions-0-type': 'complete_card',
            'actions-1-type': 'comment', 'actions-1-text': 'Done', 'actions-1-day': 'days', **values})

    def test_create_and_edit(self):
        self.client.force_login(self.ana)
        self.assertEqual(self.post_rule().status_code, 302)
        rule = Automation.objects.get()
        self.assertEqual(rule.trigger, {'type': 'column_entered', 'column': str(self.done.uuid)})
        self.assertEqual(rule.actions, [{'type': 'complete_card'}, {'type': 'comment', 'text': 'Done'}])
        self.assertContains(self.client.get(reverse('automation_manage', args=[rule.uuid])), 'Done')
        self.assertContains(self.client.get(reverse('automation_list', args=[self.board.uuid])), 'Finish')

    def test_invalid_values(self):
        self.client.force_login(self.ana)
        for values in ({'actions-1-text': ''}, {'trigger-type': ''}, {'trigger-column': str(self.card.uuid)},
                       {'trigger-type': 'column_created', 'trigger-column': ''}, {'name': ''}):
            with self.subTest(values=values):
                self.assertEqual(self.post_rule(**values).status_code, 200)
        self.assertFalse(Automation.objects.exists())

    def test_suggestions_open_filled_in(self):
        self.client.force_login(self.ana)
        for key, suggestion in get_suggestions(self.board).items():
            with self.subTest(suggestion=key):
                url = reverse('automation_create', args=[self.board.uuid, suggestion['type']])
                self.assertContains(self.client.get(url, {'suggestion': key}), 'actions-0-type')

    def test_permissions(self):
        button = self.create('card_button', actions=[{'type': 'complete_card'}])
        manage = reverse('automation_manage', args=[button.uuid])
        run = reverse('automation_run', args=[button.uuid])
        self.client.force_login(self.bruno)
        self.assertEqual(self.client.get(manage).status_code, 404)
        self.assertEqual(self.client.post(run, {'card': self.card.uuid}).status_code, 404)
        self.share(self.board, self.bruno, 'read_only')
        self.assertEqual(self.client.post(run, {'card': self.card.uuid}).status_code, 403)
        self.share(self.board, self.bruno, 'editor')
        self.assertEqual(self.client.get(manage).status_code, 403)
        self.assertEqual(self.post_rule().status_code, 403)
        self.assertEqual(self.client.get(reverse('automation_list', args=[self.board.uuid])).status_code, 200)
        self.assertEqual(self.client.post(run, {'card': self.card.uuid}).status_code, 302)
        self.assertTrue(self.get_card().completed)

    def test_card_of_another_board(self):
        button = self.create('card_button', actions=[{'type': 'complete_card'}])
        other = services.create_board(self.actor, self.organization, 'Other')
        card = services.create_card(self.actor, services.create_column(self.actor, other, 'A'), 'Card')
        self.client.force_login(self.ana)
        self.client.post(reverse('automation_run', args=[button.uuid]), {'card': card.uuid})
        card.refresh_from_db()
        self.assertFalse(card.completed)

    def test_column_of_another_board_fails(self):
        other = services.create_board(self.actor, self.organization, 'Other')
        column = services.create_column(self.actor, other, 'A')
        button = self.create('card_button', actions=[{'type': 'move_card', 'column': str(column.uuid)}])
        self.assertEqual(automations.start(self.actor, button, self.get_card()).status, 'failed')


class UndoTests(AutomationTestCase):
    def undo(self, name, values):
        """Changes the card through the interface and selects Undo. Returns the message and its action."""
        self.client.force_login(self.ana)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse(name, args=[self.card.uuid]), values)
        address = list(get_messages(response.wsgi_request))[-1].extra_tags
        message = list(get_messages(self.client.post(address).wsgi_request))[-1]
        return str(message), message.extra_tags

    def test_the_message_of_an_undo_says_when_automations_changed_the_card(self):
        services.update_card(self.actor, self.get_card(), {'due_date': date(2027, 1, 10)})
        cases = [
            ('card_move', {'column': self.done.uuid}, 'Move undone.', {'type': 'column_entered'}),
            ('card_reschedule', {'due_date': '2027-01-12'}, 'Dates restored.', {'type': 'due_set'})]
        note = 'Changes made by automations were kept.'
        history = f'View history|{reverse("history", args=["card", self.card.uuid])}'
        for name, values, message, trigger in cases:
            with self.subTest(name=name):
                self.assertEqual(self.undo(name, values), (message, ''))
                rule = self.create(trigger=trigger, actions=[{'type': 'complete_card'}])
                self.assertEqual(self.undo(name, values), (f'{message} {note}', history))
                self.assertTrue(self.get_card().completed)
                automations.delete_automation(self.actor, rule)
                services.update_card(self.actor, self.get_card(), {'completed': False})


class PreviewTests(AutomationTestCase):
    def test_preview_counts_the_cards_and_changes_nothing(self):
        services.create_card(self.actor, self.todo, 'Second')
        services.create_card(self.actor, self.done, 'Finished')
        automation = self.create('board_button', actions=[{'type': 'archive_cards', 'column': str(self.todo.uuid)}])
        entries = ActivityEntry.objects.count()
        found = preview(automation)
        self.assertEqual([(item['column'], item['total']) for item in found['columns']], [(self.todo, 2)])
        self.client.force_login(self.ana)
        self.assertContains(self.client.get(reverse('automation_preview', args=[automation.uuid])), 'To do')
        self.assertFalse(Card.objects.exclude(archived_at=None).exists())
        self.assertEqual((ActivityEntry.objects.count(), AutomationRun.objects.count()), (entries, 0))

    def test_preview_requires_permission(self):
        automation = self.create('board_button', actions=[{'type': 'archive_cards', 'column': str(self.todo.uuid)}])
        self.client.force_login(self.bruno)
        for role, status in ((None, 404), ('editor', 403)):
            if role:
                self.share(self.board, self.bruno, role)
            self.assertEqual(
                self.client.get(reverse('automation_preview', args=[automation.uuid])).status_code, status)


class DuplicateToBoardTests(AutomationTestCase):
    def setUp(self):
        super().setUp()
        self.other = services.create_board(self.actor, self.organization, 'Store', color='red')
        self.source = self.create(
            trigger={'type': 'column_entered', 'column': str(self.done.uuid)},
            actions=[{'type': 'add_label', 'label': str(self.label.uuid)}])

    def test_columns_and_labels_are_found_by_name(self):
        column = services.create_column(self.actor, self.other, 'done')
        label = services.save_label(self.actor, self.other, None, 'Urgent', 'blue')
        copy = automations.duplicate_to_board(self.actor, self.source, self.other)
        self.assertEqual((copy.trigger['column'], copy.actions[0]['label']), (str(column.uuid), str(label.uuid)))
        self.assertEqual((copy.board, copy.is_enabled), (self.other, False))

    def test_missing_items_are_named_and_nothing_is_created(self):
        with self.assertRaises(ValidationError) as caught:
            automations.duplicate_to_board(self.actor, self.source, self.other)
        for name in ('Done', 'Urgent', 'Store'):
            self.assertIn(name, caught.exception.messages[0])
        self.assertFalse(self.other.automations.exists())
