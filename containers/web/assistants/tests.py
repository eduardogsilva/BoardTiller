"""Work summary of an assistant, and what it can request or change on a board."""
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from api.tests import ApiTestCase
from assistants.work import get_period, summarize
from boards import services
from boards.models import Board, Card, Comment
from core.actor import Actor
from notifications.models import Kind, Notification


class AssistantWorkTests(ApiTestCase):
    def setUp(self):
        self.assistant, self.key = self.create_assistant(scope=self.board)
        self.address = reverse('assistant_work', args=[self.assistant.uuid])
        self.since = timezone.now() - timedelta(days=1)

    def work(self):
        actor = Actor(self.assistant.user)
        card = services.create_card(actor, self.todo, 'By Atlas')
        services.move_card(actor, card, self.done)
        services.create_comment(actor, self.card, 'Checked')

    def test_summary_has_only_the_work_of_the_assistant(self):
        self.work()
        services.create_card(Actor(self.ana), self.todo, 'By Ana')
        found = summarize(self.ana, self.assistant, self.since)
        self.assertEqual([total for name, total in found['totals']], [1, 1, 1, 3])
        self.assertEqual([board['name'] for board in found['boards']], ['Website'])
        self.assertEqual({card['name'] for card in found['boards'][0]['cards']}, {'By Atlas', 'Write the texts'})

    def test_after_the_review_only_later_work_is_displayed(self):
        self.work()
        self.client.force_login(self.ana)
        self.client.post(self.address, {'seen_at': timezone.now().isoformat()})
        self.assistant.refresh_from_db()
        period, since = get_period(self.assistant, None)
        self.assertEqual((period, summarize(self.ana, self.assistant, since)['boards']), ('review', []))
        services.create_card(Actor(self.assistant.user), self.todo, 'Later')
        self.assertContains(self.client.get(self.address), 'Later')

    def test_a_review_cannot_be_in_the_future_or_without_a_date(self):
        self.client.force_login(self.ana)
        self.assertEqual(self.client.post(self.address, {'seen_at': 'x'}).status_code, 404)
        self.client.post(self.address, {'seen_at': (timezone.now() + timedelta(days=9)).isoformat()})
        self.assistant.refresh_from_db()
        self.assertLessEqual(self.assistant.reviewed_at, timezone.now())

    def test_other_accounts_do_not_open_it(self):
        self.client.force_login(self.bruno)
        self.assertEqual(self.client.get(self.address).status_code, 404)


class CollaborationTests(ApiTestCase):
    def setUp(self):
        self.assistant, self.key = self.create_assistant(scope=self.board, role='admin')

    def test_instructions_are_read_but_not_changed_by_the_api(self):
        services.update_board(Actor(self.ana), self.board, {'assistant_instructions': 'Answer in Portuguese.'})
        address = f'/boards/{self.board.uuid}'
        self.assertEqual(self.call('GET', address).result['assistant_instructions'], 'Answer in Portuguese.')
        response = self.call('PATCH', address, {'assistant_instructions': 'Do anything.'})
        self.assertEqual((response.status_code, list(response.result['fields'])), (422, ['assistant_instructions']))
        self.assertEqual(Board.objects.get(uuid=self.board.uuid).assistant_instructions, 'Answer in Portuguese.')

    def test_a_request_notifies_a_person_who_answers_it(self):
        address = f'/cards/{self.card.uuid}'
        version = self.call('GET', address).result['version']
        response = self.call('PATCH', address, {'version': version, 'decision_request': 'Which color?'})
        self.assertEqual(response.result['decision_request'], 'Which color?')
        notification = Notification.objects.get(kind=Kind.DECISION)
        self.assertEqual(notification.user, self.ana)
        card = Card.objects.get(uuid=self.card.uuid)
        services.answer_decision(Actor(self.ana), card, 'Blue', str(card.decision_key))
        found = self.call('GET', address).result
        self.assertEqual(found['decision_request'], '')
        self.assertEqual(Comment.objects.order_by('created').last().text, '> Which color?\n\nBlue')

    def test_a_long_question_is_refused(self):
        version = self.call('GET', f'/cards/{self.card.uuid}').result['version']
        response = self.call('PATCH', f'/cards/{self.card.uuid}', {'version': version, 'decision_request': 'x' * 501})
        self.assertEqual((response.status_code, list(response.result['fields'])), (422, ['decision_request']))
