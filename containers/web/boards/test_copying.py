from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.urls import reverse

from boards import copying, scrum, services, tables
from boards.models import Board, Card
from core.actor import Actor
from core.testing import BoardTestCase
from tenancy.models import Organization


class CopyingTests(BoardTestCase):
    def setUp(self):
        self.actor = Actor(self.ana)
        services.update_card(self.actor, self.card, {'description': 'Text', 'assignees': [self.ana]})
        services.update_checklist_item(self.actor, self.item, {'completed': True})
        table = tables.create_table(self.actor, self.card, [
            {'name': 'Expense'}, {'name': 'Amount', 'type': 'number', 'decimal_places': 2, 'summary': 'sum'}])
        tables.create_rows(self.actor, table, [{'Expense': 'Hotel', 'Amount': '120.50'}])

    def check_contents(self, card):
        item = card.checklists.get().items.get()
        self.assertEqual((item.text, item.completed), ('Home', False))
        self.assertFalse(card.comments.exists())
        amount = card.table.columns.get(name='Amount')
        self.assertEqual(card.table.totals['columns'][amount.key]['value'], '120.50')
        self.assertNotEqual(card.table.uuid, self.card.table.uuid)

    def test_card(self):
        services.create_card(self.actor, self.todo, 'Last')
        card = copying.duplicate_card(self.actor, self.card)
        self.assertEqual([card.title for card in services.active_cards(self.todo)],
                         ['Write the texts', 'Write the texts (copy)', 'Last'])
        self.assertEqual((card.description, list(card.labels.all()), list(card.assignees.all())),
                         ('Text', [self.label], [self.ana]))
        self.check_contents(card)

    def test_column(self):
        services.update_column(self.actor, self.todo, {'card_limit': 3})
        self.todo.refresh_from_db()
        services.archive(self.actor, services.create_card(self.actor, self.todo, 'Archived'))
        column = copying.duplicate_column(self.actor, self.todo)
        self.assertEqual([column.name for column in services.active_columns(self.board)],
                         ['To do', 'To do (copy)', 'Done'])
        self.assertEqual(column.card_limit, 3)
        self.assertEqual([card.title for card in services.active_cards(column)], ['Write the texts'])

    def test_board_uses_its_own_labels_and_epics(self):
        epic = scrum.save_epic(self.actor, self.board, None, 'Launch', 'green')
        services.update_card(self.actor, Card.objects.get(uuid=self.card.uuid), {'epic': epic})
        new = copying.duplicate_board(self.actor, self.board, include_cards=True, color='red')
        card = Card.objects.get(column__board=new)
        self.assertEqual([column.name for column in services.active_columns(new)], ['To do', 'Done'])
        self.assertEqual((card.labels.get().name, card.labels.get().board), ('Urgent', new))
        self.assertEqual((card.epic.name, card.epic.board), ('Launch', new))
        self.assertFalse(card.assignees.exists())
        self.check_contents(card)

    def test_board_without_cards(self):
        new = copying.duplicate_board(self.actor, self.board, color='red')
        self.assertEqual((new.name, new.labels.count(), new.columns.count()), ('Website (copy)', 1, 2))
        self.assertFalse(Card.objects.filter(column__board=new).exists())

    def test_nothing_is_copied_to_another_account(self):
        self.share(self.board, self.bruno, 'editor')
        target = Organization.objects.get(tenant=self.bruno.tenant)
        with self.assertRaises(ValidationError):
            copying.duplicate_board(Actor(self.bruno), self.board, target, color='red')
        with self.assertRaises((PermissionDenied, Http404)):
            copying.duplicate_board(Actor(self.bruno), self.board, color='red')
        self.assertEqual(Board.objects.count(), 1)

    def test_people_without_permission_copy_nothing(self):
        for role, status in ((None, 404), ('read_only', 403)):
            if role:
                self.share(self.board, self.bruno, role)
            self.client.force_login(self.bruno)
            for name, target in (('card_duplicate', self.card), ('column_duplicate', self.todo)):
                with self.subTest(role=role, name=name):
                    self.assertEqual(self.client.post(reverse(name, args=[target.uuid])).status_code, status)
        self.assertEqual(Card.objects.count(), 1)

    def test_templates(self):
        for template, columns in (('', 0), ('basic', 3), ('kanban', 5), ('expenses', 3)):
            with self.subTest(template=template):
                board = copying.create_from_template(
                    self.actor, self.organization, template, name=f'Board {template}', color='red')
                self.assertEqual(board.columns.count(), columns)
        self.assertEqual(Card.objects.get(column__board=board).table.columns.count(), 4)
