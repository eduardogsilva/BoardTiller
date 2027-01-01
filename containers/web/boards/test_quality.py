"""Order of columns, undo, edition in the card, dates changed by dragging and decision requests."""
from datetime import date

from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.urls import reverse

from boards import services
from boards.models import Card, Comment
from boards.queries import get_columns
from core.actor import Actor
from core.exceptions import ConflictError
from core.testing import BoardTestCase


class QualityTestCase(BoardTestCase):
    def setUp(self):
        self.actor = Actor(self.ana)
        self.client.force_login(self.ana)

    def get_card(self):
        return Card.objects.get(uuid=self.card.uuid)

    def post(self, name, target, values=None, *args):
        return self.client.post(reverse(name, args=[target.uuid, *args]), values or {})

    def undo(self, response):
        """Sends the request of the Undo button of the last message."""
        address = list(get_messages(response.wsgi_request))[-1].extra_tags
        self.assertTrue(address)
        return self.client.post(address)


class OrderTests(QualityTestCase):
    def test_moved_columns_are_displayed_in_their_new_order(self):
        review = services.create_column(self.actor, self.board, 'Review')
        services.move_column(self.actor, review, position=0)
        self.assertEqual([column.name for column in get_columns(self.board)], ['Review', 'To do', 'Done'])
        self.post('column_move', review, {'direction': 'right'})
        self.assertEqual([column.name for column in get_columns(self.board)], ['To do', 'Review', 'Done'])


class UndoTests(QualityTestCase):
    def test_a_move_returns_the_card_to_its_place(self):
        services.create_card(self.actor, self.todo, 'Second')
        response = self.post('card_move', self.card, {'column': self.done.uuid})
        self.assertEqual(self.get_card().column, self.done)
        self.undo(response)
        self.assertEqual(self.get_card().column, self.todo)
        self.assertEqual([card.title for card in services.active_cards(self.todo)], ['Write the texts', 'Second'])

    def test_archived_cards_and_columns_return_to_their_place(self):
        services.create_card(self.actor, self.todo, 'Second')
        for kind, target in (('card', self.card), ('column', self.todo)):
            with self.subTest(kind=kind):
                response = self.client.post(reverse('item_archive', args=[kind, target.uuid]))
                target.refresh_from_db()
                self.assertIsNotNone(target.archived_at)
                self.undo(response)
                target.refresh_from_db()
                self.assertIsNone(target.archived_at)
        self.assertEqual([card.title for card in services.active_cards(self.todo)], ['Write the texts', 'Second'])
        self.assertEqual([column.name for column in get_columns(self.board)], ['To do', 'Done'])

    def test_archiving_and_undoing_return_to_the_page_of_origin(self):
        board = reverse('board_detail', args=[self.board.uuid])
        search = f'{reverse("search")}?q=texts'
        pages = [
            (f'http://testserver{search}', search), ('https://example.com/search/', board), ('', board),
            (f'http://testserver{reverse("card_detail", args=[self.card.uuid])}', board)]
        archive = reverse('item_archive', args=['card', self.card.uuid])
        for page, expected in pages:
            with self.subTest(page=page):
                response = self.client.post(archive, headers={'referer': page})
                self.assertRedirects(response, expected, fetch_redirect_response=False)
                address = list(get_messages(response.wsgi_request))[-1].extra_tags
                response = self.client.post(address, headers={'referer': page})
                self.assertRedirects(response, expected, fetch_redirect_response=False)
                self.assertIsNone(self.get_card().archived_at)



class CardFieldTests(QualityTestCase):
    def save(self, group, **values):
        return self.post('card_field', self.card, values, group)

    def test_each_group_changes_only_its_own_fields(self):
        services.update_card(self.actor, self.get_card(), {'description': 'Kept', 'due_date': date(2027, 1, 10)})
        self.save('title', title='New title', version=1, description='Ignored')
        card = self.get_card()
        self.assertEqual((card.title, card.description, card.due_date), ('New title', 'Kept', date(2027, 1, 10)))
        self.assertEqual(list(card.labels.all()), [self.label])

    def test_a_newer_description_is_not_replaced(self):
        old = self.get_card().version
        services.update_card(self.actor, self.get_card(), {'description': 'Newer'})
        response = self.save('description', description='Mine', version=old)
        self.assertContains(response, 'Mine', status_code=409)
        self.assertEqual(self.get_card().description, 'Newer')

    def test_invalid_groups_and_people_without_permission(self):
        self.assertEqual(self.save('completed', completed='on').status_code, 404)
        self.share(self.board, self.bruno, 'read_only')
        self.client.force_login(self.bruno)
        self.assertEqual(self.save('title', title='x', version=1).status_code, 403)
        self.assertEqual(self.get_card().title, 'Write the texts')


class RescheduleTests(QualityTestCase):
    def setUp(self):
        super().setUp()
        self.set_dates(date(2027, 1, 5), date(2027, 1, 8))

    def set_dates(self, start, due):
        services.update_card(self.actor, self.get_card(), {'start_date': start, 'due_date': due})

    def get_dates(self):
        card = self.get_card()
        return card.start_date, card.due_date

    def test_dragging_to_a_day_moves_both_dates_and_can_be_undone(self):
        response = self.post('card_reschedule', self.card, {'due_date': '2027-01-10'})
        self.assertEqual(self.get_dates(), (date(2027, 1, 7), date(2027, 1, 10)))
        self.undo(response)
        self.assertEqual(self.get_dates(), (date(2027, 1, 5), date(2027, 1, 8)))

    def test_each_edge_moves_one_date(self):
        self.post('card_reschedule', self.card, {'part': 'start', 'days': '-2'})
        self.assertEqual(self.get_dates(), (date(2027, 1, 3), date(2027, 1, 8)))
        self.post('card_reschedule', self.card, {'part': 'end', 'days': '3'})
        self.assertEqual(self.get_dates(), (date(2027, 1, 3), date(2027, 1, 11)))

    def test_invalid_changes_keep_the_dates(self):
        self.post('card_reschedule', self.card, {'part': 'start', 'days': '30'})
        self.post('card_reschedule', self.card, {'days': '99999999'})
        self.assertEqual(self.post('card_reschedule', self.card, {'days': 'x'}).status_code, 404)
        self.assertEqual(self.get_dates(), (date(2027, 1, 5), date(2027, 1, 8)))
        self.set_dates(None, None)
        self.post('card_reschedule', self.card, {'days': '1'})
        self.assertEqual(self.get_dates(), (None, None))


class DecisionTests(QualityTestCase):
    def test_the_answer_keeps_the_question_in_a_comment(self):
        self.post('card_decision', self.card, {'decision_request': 'Which color?'})
        self.assertEqual(self.get_card().decision_request, 'Which color?')
        self.assertContains(self.client.get(reverse('my_cards')), 'Write the texts')
        self.post('card_decision', self.card, {'answer': 'Blue', 'decision_key': self.get_card().decision_key})
        comment = Comment.objects.order_by('created').last()
        self.assertEqual((comment.text, comment.author), ('> Which color?\n\nBlue', self.ana))
        self.assertEqual(self.get_card().decision_request, '')

    def test_empty_and_repeated_answers_are_refused(self):
        services.update_card(self.actor, self.get_card(), {'decision_request': 'Which color?'})
        key = str(self.get_card().decision_key)
        with self.assertRaises(ValidationError):
            services.answer_decision(self.actor, self.get_card(), '', key)
        services.answer_decision(self.actor, self.get_card(), 'Blue', key)
        with self.assertRaises(ConflictError):
            services.answer_decision(self.actor, self.get_card(), 'Red', key)
        self.assertEqual(Comment.objects.filter(card=self.card).count(), 2)

    def test_an_answer_is_refused_when_the_question_changed(self):
        services.update_card(self.actor, self.get_card(), {'decision_request': 'Cancel the booking?'})
        total = Comment.objects.count()
        response = self.post('card_decision', self.card, {
            'answer': 'Yes, approve', 'question': 'Approve the cost?', 'decision_key': self.card.decision_key})
        for text in ('Approve the cost?', 'Cancel the booking?', 'Yes, approve'):
            self.assertContains(response, text, status_code=409)
        self.assertEqual(Comment.objects.count(), total)
        self.assertEqual(self.get_card().decision_request, 'Cancel the booking?')

    def test_an_answer_is_refused_when_the_same_question_was_requested_again(self):
        services.update_card(self.actor, self.get_card(), {'decision_request': 'Approve the cost?'})
        former = self.get_card().decision_key
        for values in (
                {'decision_request': ''}, {'description': 'Cost: 900'}, {'decision_request': 'Approve the cost?'}):
            services.update_card(self.actor, self.get_card(), values)
        total = Comment.objects.count()
        response = self.post('card_decision', self.card, {
            'answer': 'Only 100', 'question': 'Approve the cost?', 'decision_key': former})
        self.assertContains(response, 'Only 100', status_code=409)
        self.assertEqual(Comment.objects.count(), total)
        self.assertEqual(self.get_card().decision_request, 'Approve the cost?')
        # Other changes do not refuse an answer to the request that is still pending.
        key = self.get_card().decision_key
        services.update_card(self.actor, self.get_card(), {'title': 'Another title'})
        self.post('card_decision', self.card, {'answer': 'Yes', 'decision_key': key})
        self.assertEqual(self.get_card().decision_request, '')
