from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from boards import services
from boards.models import BoardPreference, Card
from core.actor import Actor
from core.testing import BoardTestCase


class ViewTests(BoardTestCase):
    def setUp(self):
        self.actor = Actor(self.ana)
        self.url = reverse('board_detail', args=[self.board.uuid])
        self.today = timezone.localdate()
        self.client.force_login(self.ana)

    def select(self, **values):
        return self.client.post(reverse('board_display', args=[self.board.uuid]), values)

    def update(self, **values):
        services.update_card(self.actor, Card.objects.get(uuid=self.card.uuid), values)

    def test_the_view_is_saved_for_each_person(self):
        self.share(self.board, self.bruno, 'read_only')
        self.select(view='list')
        self.assertContains(self.client.get(self.url), 'id="board-list"')
        self.client.force_login(self.bruno)
        self.assertNotContains(self.client.get(self.url), 'id="board-list"')
        self.select(view='calendar')
        self.assertContains(self.client.get(self.url), 'id="board-calendar"')
        self.assertEqual(BoardPreference.objects.count(), 2)

    def test_invalid_values_and_other_accounts(self):
        self.select(view='other')
        self.assertFalse(BoardPreference.objects.exists())
        self.client.force_login(self.bruno)
        self.assertEqual(self.select(view='list').status_code, 404)

    def test_list_order_keeps_empty_values_at_the_end(self):
        for title, days in (('Late', 9), ('Early', 1)):
            services.create_card(self.actor, self.todo, title, due_date=self.today + timedelta(days=days))
        self.select(view='list')
        for sort, expected in (('due_date', ['Early', 'Late']), ('-due_date', ['Late', 'Early'])):
            cards = self.client.get(self.url, {'sort': sort}).context['list_cards']
            self.assertEqual([card.title for card in cards], [*expected, 'Write the texts'])

    def test_calendar(self):
        self.update(due_date=self.today)
        self.select(view='calendar')
        self.assertContains(self.client.get(self.url), 'Write the texts')
        other = self.client.get(self.url, {'month': (self.today + timedelta(days=100)).isoformat()})
        self.assertNotContains(other, 'month-card')
        self.assertEqual(self.client.get(self.url, {'month': '2026-99-99'}).status_code, 200)

    def test_timeline(self):
        self.update(start_date=self.today - timedelta(days=300), due_date=self.today + timedelta(days=300))
        self.select(view='timeline')
        row = self.client.get(self.url).context['timeline_rows'][0]
        self.assertEqual((row['left'], row['width']), ('0.000', '100.000'))
        later = self.client.get(self.url, {'date': (self.today + timedelta(days=400)).isoformat()})
        self.assertEqual(later.context['timeline_rows'], [])

    def test_groups_repeat_cards_with_two_labels(self):
        label = services.save_label(self.actor, self.board, None, 'Extra', 'red')
        self.update(labels=[self.label, label])
        services.create_card(self.actor, self.todo, 'No labels')
        self.select(group='label')
        lanes = self.client.get(self.url).context['lanes']
        self.assertEqual([lane['total'] for lane in lanes], [1, 1, 1])

    def test_column_limit_warns_without_blocking(self):
        url = reverse('column_update', args=[self.todo.uuid])
        self.client.post(url, {'name': 'To do', 'card_limit': 1})
        self.assertNotContains(self.client.get(self.url), 'is-over-limit')
        services.create_card(self.actor, self.todo, 'Second')
        self.assertContains(self.client.get(self.url), 'is-over-limit')
        self.client.post(url, {'name': 'To do', 'card_limit': 0})
        self.todo.refresh_from_db()
        self.assertEqual(self.todo.card_limit, 1)

    def test_time_in_column(self):
        moment = timezone.now() - timedelta(days=5)
        Card.objects.update(entered_column_at=moment)
        self.assertNotContains(self.client.get(self.url), '5 days')
        self.client.post(reverse('board_manage', args=[self.board.uuid]), {
            'name': 'Website', 'organization': self.organization.uuid, 'color': 'blue', 'mode': 'kanban',
            'shows_column_age': 'on'})
        self.assertContains(self.client.get(self.url), '5 days')
        card = Card.objects.get(uuid=self.card.uuid)
        services.move_card(self.actor, card, self.todo, position=0)
        self.assertEqual(card.days_in_column, 5)
        services.move_card(self.actor, card, self.done)
        self.assertEqual(Card.objects.get(uuid=card.uuid).days_in_column, 0)

    def test_functions_require_admin(self):
        self.share(self.board, self.bruno, 'editor')
        self.client.force_login(self.bruno)
        self.assertEqual(self.client.get(reverse('board_manage', args=[self.board.uuid])).status_code, 403)
