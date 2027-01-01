from datetime import timedelta
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from activity.models import ActivityEntry
from boards import scrum, services
from boards.charts import build_burndown, get_scale
from boards.models import Board, Card, Epic, Sprint, SprintDay
from core.actor import Actor
from core.testing import BoardTestCase


class ScrumTestCase(BoardTestCase):
    def setUp(self):
        self.actor = Actor(self.ana)
        self.today = timezone.localdate()
        self.client.force_login(self.ana)

    def enable(self, **values):
        scrum.set_functions(self.actor, self.board, {'mode': 'scrum', **values})
        return self.board.sprints.first()

    def create_sprint(self, name='Next'):
        return scrum.create_sprint(
            self.actor, self.board, name, self.today + timedelta(days=20), self.today + timedelta(days=33))

    def create_card(self, title, **values):
        return services.create_card(self.actor, self.todo, title, **values)

    def get_card(self):
        return Card.objects.get(uuid=self.card.uuid)


class ModeTests(ScrumTestCase):
    def test_enabling_keeps_the_cards_on_the_board(self):
        sprint = self.enable()
        self.assertEqual((sprint.status, sprint.cards_planned), ('active', 1))
        response = self.client.get(reverse('board_detail', args=[self.board.uuid]))
        self.assertContains(response, 'Write the texts')

    def test_backlog_column(self):
        services.create_card(self.actor, self.done, 'Other')
        sprint = self.enable(backlog_column=self.todo)
        self.assertEqual(sprint.cards.get().title, 'Other')
        self.assertEqual(scrum.get_plan_cards(self.board).get(), self.card)

    def test_changing_the_mode_loses_nothing(self):
        sprint = self.enable()
        epic = scrum.save_epic(self.actor, self.board, None, 'Launch', 'blue')
        services.update_card(self.actor, self.get_card(), {'points': 5, 'epic': epic, 'sprint': None})
        url = reverse('board_detail', args=[self.board.uuid])
        self.assertNotContains(self.client.get(url), 'class="card-tile"')
        scrum.set_functions(self.actor, self.board, {'mode': 'kanban'})
        self.assertContains(self.client.get(url), 'class="card-tile"')
        self.assertEqual(self.client.get(reverse('backlog', args=[self.board.uuid])).status_code, 404)
        scrum.set_functions(self.actor, self.board, {'mode': 'scrum'})
        card = self.get_card()
        self.assertEqual((card.points, card.epic, card.sprint), (5, epic, None))
        self.assertEqual(self.board.sprints.get(), sprint)


class SprintTests(ScrumTestCase):
    def test_only_one_active_sprint(self):
        self.enable()
        other = self.create_sprint()
        with self.assertRaises(ValidationError):
            scrum.start_sprint(self.actor, other)
        other.refresh_from_db()
        self.assertEqual(other.status, 'planned')

    def test_completing_moves_the_unfinished_cards(self):
        sprint = self.enable()
        done = self.create_card('Finished', sprint=sprint, points=3, completed=True)
        services.update_card(self.actor, self.get_card(), {'points': 8})
        target = self.create_sprint()
        scrum.complete_sprint(self.actor, sprint, target)
        done.refresh_from_db()
        sprint.refresh_from_db()
        self.assertEqual((done.sprint, self.get_card().sprint), (sprint, target))
        self.assertEqual((sprint.points_completed, sprint.cards_completed), (3, 1))
        with self.assertRaises(ValidationError):
            services.update_card(self.actor, self.get_card(), {'sprint': sprint})

    def test_card_reopened_after_the_sprint_returns_to_the_backlog(self):
        sprint = self.enable()
        services.update_card(self.actor, self.get_card(), {'completed': True})
        scrum.complete_sprint(self.actor, sprint)
        self.assertFalse(scrum.get_plan_cards(self.board).exists())
        services.update_card(self.actor, self.get_card(), {'completed': False})
        self.assertEqual(scrum.get_plan_cards(self.board).get(), self.card)

    def test_only_planned_sprints_can_be_deleted(self):
        sprint = self.enable()
        with self.assertRaises(ValidationError):
            scrum.delete_sprint(self.actor, sprint)
        target = self.create_sprint()
        card = self.create_card('Planned', sprint=target)
        scrum.delete_sprint(self.actor, target)
        card.refresh_from_db()
        self.assertIsNone(card.sprint)

    def test_priority(self):
        self.enable()
        cards = [self.create_card(title) for title in 'ABC']
        scrum.plan_card(self.actor, cards[2], None, position=0)
        scrum.plan_card(self.actor, cards[0], None, before=cards[1].uuid)
        self.assertEqual([card.title for card in scrum.get_plan_cards(self.board)], ['C', 'A', 'B'])
        sprint = self.create_sprint()
        scrum.plan_card(self.actor, cards[0], sprint)
        self.assertEqual(scrum.get_plan_cards(self.board, sprint).get(), cards[0])

    def test_items_of_other_boards_are_refused(self):
        self.enable()
        other = services.create_board(self.actor, self.organization, 'Other')
        scrum.set_functions(self.actor, other, {'mode': 'scrum'})
        epic = scrum.save_epic(self.actor, other, None, 'Other', 'blue')
        sprint = scrum.create_sprint(self.actor, other, 'Other', self.today, self.today)
        for values in ({'epic': epic}, {'sprint': sprint}, {'points': 4}, {'type': 'other'}):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                services.update_card(self.actor, self.get_card(), values)


    def test_cards_outside_the_sprint_are_not_displayed(self):
        sprint = self.enable()
        waiting = self.create_card('Waiting')
        second = self.create_card('Second', sprint=sprint)
        self.assertEqual(list(services.displayed_cards(self.todo)), [self.card, second])
        third = self.create_card('Third', sprint=sprint)
        services.move_card(self.actor, third, self.todo, position=1)
        self.assertEqual(list(services.displayed_cards(self.todo)), [self.card, third, second])
        self.assertEqual(scrum.get_plan_cards(self.board).get(), waiting)


class ChartTests(ScrumTestCase):
    def test_burndown(self):
        services.update_card(self.actor, self.get_card(), {'points': 8})
        sprint = self.enable()
        Sprint.objects.update(start_date=self.today - timedelta(days=3), points_planned=8)
        sprint.refresh_from_db()
        SprintDay.objects.all().delete()
        SprintDay.objects.create(sprint=sprint, date=self.today - timedelta(days=2), points=6, cards=1)
        data = scrum.get_burndown(sprint)
        self.assertEqual([day['remaining'] for day in data['days']][:5], [8, 6, 6, 8, None])
        self.assertEqual((data['unit'], data['days'][0]['ideal'], data['days'][-1]['ideal']), ('points', 8, 0))

    def test_empty_sprint_and_scale(self):
        self.assertEqual([get_scale(value) for value in (0, 4, 5, 90)], [(1, 1), (4, 1), (6, 2), (100, 50)])
        sprint = self.enable()
        Card.objects.all().delete()
        build_burndown(scrum.get_burndown(sprint)['days'])

    def test_the_last_record_of_the_day_remains(self):
        sprint = self.enable()
        services.update_card(self.actor, self.get_card(), {'completed': True})
        scrum.save_sprint_days()
        self.assertEqual(sprint.days.get().cards, 0)


class PageTests(ScrumTestCase):
    def test_complete_flow(self):
        self.client.post(reverse('board_manage', args=[self.board.uuid]), {
            'name': 'Website', 'organization': self.organization.uuid, 'color': 'blue', 'mode': 'scrum'})
        backlog = reverse('backlog', args=[self.board.uuid])
        self.client.post(reverse('backlog_card_create', args=[self.board.uuid]), {'title': 'Sign in', 'type': 'story'})
        story = Card.objects.get(title='Sign in')
        self.assertEqual(story.description, 'As a ..., I want ..., so that ...')
        self.client.post(reverse('epic_list', args=[self.board.uuid]), {'name': 'Accounts', 'color': 'blue'})
        self.client.post(reverse('sprint_create', args=[self.board.uuid]), {
            'name': 'Second', 'start_date': self.today, 'end_date': self.today + timedelta(days=7)})
        second = Sprint.objects.get(name='Second')
        self.client.post(reverse('card_plan', args=[story.uuid]), {'sprint': second.uuid})
        self.client.post(reverse('card_manage', args=[story.uuid]), {
            'title': 'Sign in', 'type': 'story', 'points': 5, 'epic': Epic.objects.get().uuid, 'sprint': second.uuid,
            'version': Card.objects.get(title='Sign in').version})
        story.refresh_from_db()
        self.assertEqual((story.points, story.epic.name, story.sprint), (5, 'Accounts', second))
        self.assertContains(self.client.get(backlog), 'Sign in')
        active = Sprint.objects.get(status='active')
        self.assertEqual(self.client.get(reverse('sprint_complete', args=[active.uuid])).status_code, 200)
        self.client.post(reverse('sprint_complete', args=[active.uuid]), {'target': ''})
        self.client.post(reverse('sprint_start', args=[second.uuid]))
        report = self.client.get(reverse('sprint_report', args=[self.board.uuid]))
        self.assertContains(report, 'Burndown')
        self.assertContains(report, 'Velocity')
        self.assertTrue(ActivityEntry.objects.filter(object_type='sprint', action='started').exists())
        board = reverse('board_detail', args=[self.board.uuid])
        self.assertContains(self.client.get(board), 'Sign in')
        self.client.post(reverse('board_display', args=[self.board.uuid]), {'group': 'epic'})
        self.assertContains(self.client.get(board), 'Accounts')
        self.client.post(reverse('card_create', args=[self.todo.uuid]), {'title': 'On the board'})
        self.assertEqual(Card.objects.get(title='On the board').sprint, second)

    def test_permissions(self):
        sprint = self.enable()
        epic = scrum.save_epic(self.actor, self.board, None, 'Launch', 'blue')
        urls = [
            reverse('sprint_create', args=[self.board.uuid]), reverse('epic_list', args=[self.board.uuid]),
            reverse('sprint_manage', args=[self.board.uuid, sprint.uuid]), reverse('sprint_start', args=[sprint.uuid]),
            reverse('sprint_complete', args=[sprint.uuid]), reverse('sprint_delete', args=[sprint.uuid]),
            reverse('epic_manage', args=[self.board.uuid, epic.uuid]), reverse('epic_delete', args=[epic.uuid]),
            reverse('card_plan', args=[self.card.uuid])]
        pages = [reverse('backlog', args=[self.board.uuid]), reverse('sprint_report', args=[self.board.uuid])]
        self.client.force_login(self.bruno)
        for url in urls:
            self.assertEqual(self.client.post(url).status_code, 404, url)
        for url in pages:
            self.assertEqual(self.client.get(url).status_code, 404, url)
        self.share(self.board, self.bruno, 'read_only')
        for url in urls:
            self.assertEqual(self.client.post(url).status_code, 403, url)
        for url in pages:
            self.assertEqual(self.client.get(url).status_code, 200, url)


class ApiTests(ScrumTestCase):
    def call(self, method, path, data=None, status=200):
        response = getattr(self.client, method)(
            f'/api/v1{path}', data=data, content_type='application/json',
            headers={'Authorization': f'Bearer {self.key}', 'Idempotency-Key': uuid4().hex})
        self.assertEqual(response.status_code, status, response.content)
        return response.json() if response.content else None

    def test_an_assistant_plans_a_sprint(self):
        self.enable()
        self.key = self.create_assistant(scope=self.board)[1]
        board = f'/boards/{self.board.uuid}'
        epic = self.call('post', f'{board}/epics', {'name': 'Accounts'}, 201)
        sprint = self.call('post', f'{board}/sprints', {
            'name': 'Second', 'start_date': '2027-02-01', 'end_date': '2027-02-14'}, 201)
        card = self.call('post', f'/columns/{self.todo.uuid}/cards', {
            'title': 'Sign in', 'type': 'story', 'points': 5, 'epic': epic['uuid']}, 201)
        self.assertEqual((card['points'], card['sprint_uuid']), (5, None))
        self.assertEqual(self.call('get', f'{board}/backlog')['total'], 1)
        planned = self.call('post', f'/cards/{card["uuid"]}/plan', {'sprint': sprint['uuid'], 'position': 0})
        self.assertEqual(planned['sprint_uuid'], sprint['uuid'])
        self.assertEqual(self.call('get', f'{board}/backlog?sprint={sprint["uuid"]}')['total'], 1)
        self.call('patch', f'/cards/{card["uuid"]}', {'version': planned['version'], 'points': 4}, 422)
        self.call('post', f'/sprints/{sprint["uuid"]}/start', {}, 422)
        found = self.call('get', board)
        self.assertEqual([item['name'] for item in found['sprints']], ['Sprint 1', 'Second'])
        self.call('post', f'/sprints/{found["sprints"][0]["uuid"]}/complete', {'target': sprint['uuid']})
        self.assertEqual(self.call('post', f'/sprints/{sprint["uuid"]}/start', {})['cards_planned'], 2)
        self.assertEqual(Board.objects.get(uuid=self.board.uuid).mode, 'scrum')
