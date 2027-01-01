import json
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from activity.models import ActivityEntry
from api.models import ApiUsage
from assistants.models import ApiKey
from assistants.services import create_api_key
from boards import services
from boards.models import Card
from core.actor import Actor
from core.testing import BoardTestCase
from tenancy.models import Organization


class ApiTestCase(BoardTestCase):
    def call(self, method, path, body=None, key=None, **headers):
        response = self.client.generic(
            method, f'/api/v1{path}', json.dumps(body) if body is not None else '', content_type='application/json',
            headers={'Authorization': f'Bearer {key or self.key}', **headers})
        response.result = json.loads(response.content) if response.content else None
        return response


class ApiAccessTests(ApiTestCase):
    def setUp(self):
        self.assistant, self.key = self.create_assistant(scope=self.board)

    def test_invalid_expired_and_revoked_keys_are_rejected(self):
        self.assertEqual(self.call('GET', '/me', key='bt_wrong').status_code, 401)
        self.assertEqual(self.client.get('/api/v1/me').status_code, 401)
        ApiKey.objects.update(expires_at=timezone.localdate() - timedelta(days=1))
        self.assertEqual(self.call('GET', '/me').status_code, 401)
        ApiKey.objects.update(expires_at=None, revoked_at=timezone.now())
        self.assertEqual(self.call('GET', '/me').status_code, 401)

    def test_only_shared_boards_are_visible(self):
        other = services.create_board(Actor(self.ana), self.organization, 'Private')
        column = services.create_column(Actor(self.ana), other, 'To do')
        card = services.create_card(Actor(self.ana), column, 'Hidden')
        self.assertEqual([board['name'] for board in self.call('GET', '/boards').result], ['Website'])
        self.assertEqual(self.call('GET', '/cards?search=Hidden').result['total'], 0)
        for method, path, body in [
            ('GET', f'/boards/{other.uuid}', None), ('GET', f'/cards/{card.uuid}', None),
            ('PATCH', f'/cards/{card.uuid}', {'version': 1, 'title': 'x'}),
            ('POST', f'/columns/{column.uuid}/cards', {'title': 'x'}),
            ('POST', f'/cards/{self.card.uuid}/move', {'column': str(column.uuid)}),
            ('POST', f'/cards/{card.uuid}/archive', None), ('DELETE', f'/cards/{card.uuid}', None),
            ('GET', f'/changes?since=2020-01-01T00:00:00Z&board={other.uuid}', None),
        ]:
            with self.subTest(method=method, path=path):
                self.assertEqual(self.call(method, path, body).status_code, 404)

    def test_read_only_assistant_changes_nothing(self):
        assistant, key = self.create_assistant('Reader', self.board, 'read_only')
        for method, path, body in [
            ('POST', f'/columns/{self.todo.uuid}/cards', {'title': 'x'}),
            ('PATCH', f'/cards/{self.card.uuid}', {'version': 1, 'title': 'x'}),
            ('POST', f'/cards/{self.card.uuid}/comments', {'text': 'x'}),
            ('POST', f'/cards/{self.card.uuid}/move', {'column': str(self.done.uuid)}),
            ('POST', f'/boards/{self.board.uuid}/columns', {'name': 'x'}),
            ('PATCH', f'/boards/{self.board.uuid}', {'name': 'x'}),
        ]:
            with self.subTest(method=method, path=path):
                self.assertEqual(self.call(method, path, body, key).status_code, 403)
        self.assertEqual(self.call('GET', f'/boards/{self.board.uuid}', key=key).status_code, 200)

    def test_one_key_works_in_several_organizations(self):
        work = Organization.objects.create(tenant=self.ana.tenant, name='Work')
        actor = Actor(self.ana)
        for name in ('First', 'Second'):
            services.create_board(actor, work, name)
        other = Organization.objects.create(tenant=self.ana.tenant, name='Private')
        hidden = services.create_board(actor, other, 'Hidden')
        private = services.create_board(actor, self.organization, 'Not shared')
        self.share(work, self.assistant.user, 'read_only')
        roles = {board['name']: board['role'] for board in self.call('GET', '/boards').result}
        self.assertEqual(roles, {'First': 'read_only', 'Second': 'read_only', 'Website': 'editor'})
        for board in (hidden, private):
            self.assertEqual(self.call('GET', f'/boards/{board.uuid}').status_code, 404)
        places = {place['name']: place['all_boards'] for place in self.call('GET', '/me').result['organizations']}
        self.assertEqual(places, {'Personal': False, 'Work': True})

    def test_admin_assistant_creates_boards_only_in_its_organization(self):
        assistant, key = self.create_assistant('Manager', self.organization, 'admin')
        other = Organization.objects.create(tenant=self.ana.tenant, name='Work')
        response = self.call('POST', '/boards', {'organization': str(self.organization.uuid), 'name': 'New'}, key)
        self.assertEqual(response.status_code, 201)
        response = self.call('POST', '/boards', {'organization': str(other.uuid), 'name': 'New'}, key)
        self.assertEqual(response.status_code, 404)

    def test_assistant_cannot_sign_in(self):
        self.assistant.user.set_password('test-only-Pass-123')
        self.assistant.user.save()
        response = self.client.post(
            '/sign-in/', {'username': self.assistant.user.username, 'password': 'test-only-Pass-123'})
        self.assertEqual(response.status_code, 200)


class ApiBoardTests(ApiTestCase):
    def setUp(self):
        self.assistant, self.key = self.create_assistant(scope=self.board)

    def test_complete_flow_is_attributed_to_the_assistant(self):
        me = self.call('GET', '/me').result
        self.assertEqual((me['name'], me['kind']), ('Atlas', 'assistant'))
        card = self.call('POST', f'/columns/{self.todo.uuid}/cards', {
            'title': 'Plan', 'due_date': '2027-01-15', 'labels': [str(self.label.uuid)], 'assignees': [me['uuid']],
        }).result
        self.assertEqual(card['due_date'], '2027-01-15')
        self.assertEqual(self.call('GET', '/me/cards').result['total'], 1)
        checklist = self.call('POST', f'/cards/{card["uuid"]}/checklists', {'title': 'Steps', 'items': ['A', 'B']})
        item = checklist.result['items'][0]
        self.call('PATCH', f'/checklist-items/{item["uuid"]}', {'completed': True})
        self.call('POST', f'/cards/{card["uuid"]}/comments', {'text': 'Started'})
        self.call('POST', f'/cards/{card["uuid"]}/move', {'column': str(self.done.uuid), 'position': 0})
        updated = self.call('PATCH', f'/cards/{card["uuid"]}', {'version': card['version'], 'completed': True}).result
        self.assertTrue(updated['completed'])
        self.assertEqual(updated['checklist_items_completed'], 1)
        self.assertEqual(updated['comments'][0]['author']['name'], 'Atlas')
        entry = ActivityEntry.objects.filter(action='moved').get()
        self.assertEqual((entry.user, entry.origin, entry.api_key_name), (self.assistant.user, 'api', 'Main'))

    def test_outdated_version_returns_409(self):
        path = f'/cards/{self.card.uuid}'
        self.assertEqual(self.call('PATCH', path, {'version': 1, 'title': 'A'}).status_code, 200)
        response = self.call('PATCH', path, {'version': 1, 'title': 'B'})
        self.assertEqual((response.status_code, response.result['code']), (409, 'version_conflict'))

    def test_partial_update_keeps_the_other_fields(self):
        path = f'/cards/{self.card.uuid}'
        self.call('PATCH', path, {'version': 1, 'due_date': '2027-01-15'})
        card = self.call('PATCH', path, {'version': 2, 'description': 'Text'}).result
        self.assertEqual((card['due_date'], card['labels'][0]['name']), ('2027-01-15', 'Urgent'))
        self.assertIsNone(self.call('PATCH', path, {'version': 3, 'due_date': None}).result['due_date'])

    def test_idempotency_key_prevents_duplicates(self):
        path = f'/columns/{self.todo.uuid}/cards'
        headers = {'Idempotency-Key': 'one'}
        first = self.call('POST', path, {'title': 'Once'}, **headers).result
        second = self.call('POST', path, {'title': 'Once'}, **headers).result
        self.assertEqual(first['uuid'], second['uuid'])
        self.assertEqual(Card.objects.filter(title='Once').count(), 1)
        self.assertEqual(self.call('POST', path, {'title': 'Other'}, **headers).status_code, 422)

    def test_changes_show_the_work_of_others(self):
        ActivityEntry.objects.update(created=timezone.now() - timedelta(minutes=1))
        response = self.call('GET', '/changes?since=2020-01-01T00:00:00Z').result
        summaries = [change['summary'] for change in response['changes']]
        self.assertIn('ana commented on "Write the texts"', summaries)
        self.assertFalse([summary for summary in summaries if 'role' in summary])
        since = response['next_since'].replace('+', '%2B')
        self.assertEqual(self.call('GET', f'/changes?since={since}').result['changes'], [])

    def test_invalid_values_return_422_with_the_field(self):
        response = self.call('POST', f'/columns/{self.todo.uuid}/cards', {'title': ''})
        self.assertEqual(response.status_code, 422)
        self.assertIn('title', response.result['fields'])
        response = self.call('POST', f'/columns/{self.todo.uuid}/cards', {'title': 'x', 'due_date': 'tomorrow'})
        self.assertIn('due_date', response.result['fields'])
        response = self.call('PATCH', f'/cards/{self.card.uuid}', {'version': 1, 'assignees': [str(self.bruno.uuid)]})
        self.assertIn('assignees', response.result['fields'])

    def test_every_read_endpoint_and_the_specification(self):
        for path in ['/me', '/me/cards', '/organizations', '/boards', f'/boards/{self.board.uuid}',
                     f'/boards/{self.board.uuid}/archived', f'/cards/{self.card.uuid}', '/cards?due=none']:
            with self.subTest(path=path):
                response = self.call('GET', path)
                self.assertEqual(response.status_code, 200)
                self.assertNotIn('"id"', response.content.decode())
        self.assertEqual(self.client.get('/api/v1/openapi.json').status_code, 200)
        self.assertContains(self.client.get('/api/v1/guide.md'), 'Idempotency-Key')


@override_settings(API_REQUESTS_PER_MINUTE=4, API_CHANGES_PER_MINUTE=2, API_INVALID_KEYS_PER_MINUTE=2)
class LimitTests(ApiTestCase):
    def setUp(self):
        self.assistant, self.key = self.create_assistant(scope=self.board)
        self.clock = self.enterContext(patch('api.limits.now'))
        self.clock.return_value = datetime(2027, 1, 15, 12, 0, 35, tzinfo=UTC)

    def create_card(self, title='New', **headers):
        return self.call('POST', f'/columns/{self.todo.uuid}/cards', {'title': title}, **headers)

    def test_requests_over_the_limit_wait_for_the_next_minute(self):
        for number in range(4):
            self.assertEqual(self.call('GET', '/me').status_code, 200)
        response = self.call('GET', '/me')
        self.assertEqual((response.status_code, response['Retry-After']), (429, '25'))
        self.assertEqual(response.result['code'], 'too_many_requests')
        self.clock.return_value += timedelta(seconds=25)
        self.assertEqual(self.call('GET', '/me').status_code, 200)

    def test_refused_change_is_repeated_with_the_same_key(self):
        self.create_card()
        self.create_card()
        headers = {'Idempotency-Key': 'third'}
        self.assertEqual(self.create_card('Third', **headers).status_code, 429)
        self.assertFalse(Card.objects.filter(title='Third').exists())
        self.assertEqual(self.call('GET', '/me').status_code, 200)
        self.clock.return_value += timedelta(minutes=1)
        self.assertLess(self.create_card('Third', **headers).status_code, 300)
        self.assertEqual(Card.objects.filter(title='Third').count(), 1)

    def test_keys_of_an_assistant_share_the_limit_and_assistants_do_not(self):
        second_key = create_api_key(Actor(self.ana), self.assistant, 'Second', None)[1]
        for key in (self.key, second_key, self.key, second_key):
            self.call('GET', '/me', key=key)
        self.assertEqual(self.call('GET', '/me', key=second_key).status_code, 429)
        other_key = self.create_assistant('Other', self.board)[1]
        self.assertEqual(self.call('GET', '/me', key=other_key).status_code, 200)
        self.client.force_login(self.ana)
        page = reverse('assistant_detail', args=[self.assistant.uuid])
        self.assertContains(self.client.get(page), 'Request limit last reached')

    def test_invalid_keys_do_not_block_valid_ones_from_the_same_address(self):
        statuses = [self.call('GET', '/me', key='bt_wrong').status_code for number in range(3)]
        self.assertEqual(statuses, [401, 401, 429])
        self.assertEqual(self.call('GET', '/me').status_code, 200)

    def test_old_counts_are_deleted(self):
        self.call('GET', '/me')
        self.clock.return_value += timedelta(hours=2)
        self.call('GET', '/me')
        self.assertEqual(ApiUsage.objects.count(), 1)

    @override_settings(API_REQUESTS_PER_MINUTE=0, API_CHANGES_PER_MINUTE=0, API_INVALID_KEYS_PER_MINUTE=0)
    def test_zero_disables_the_limits(self):
        for number in range(6):
            self.assertLess(self.create_card().status_code, 300)
            self.assertEqual(self.call('GET', '/me', key='bt_wrong').status_code, 401)
        self.assertContains(self.client.get('/api/v1/guide.md'), 'This installation has no request limits.')


class RequestValidationTests(ApiTestCase):
    def setUp(self):
        self.assistant, self.key = self.create_assistant(scope=self.board)

    def test_unknown_fields_change_nothing(self):
        for method, path, body in [
            ('POST', f'/columns/{self.todo.uuid}/cards', {'title': 'New', 'deadline': '2027-01-10'}),
            ('PATCH', f'/cards/{self.card.uuid}', {'version': 1, 'title': 'Changed', 'deadline': '2027-01-10'}),
        ]:
            with self.subTest(method=method):
                response = self.call(method, path, body)
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.result['fields'], {'deadline': ['Unknown field.']})
        self.assertEqual([card.title for card in Card.objects.all()], ['Write the texts'])

    def test_unknown_addresses_answer_in_json(self):
        for path in ('/unknown', '/cards/unknown/more'):
            response = self.call('GET', path)
            self.assertEqual((response.status_code, response['Content-Type'].split(';')[0]), (404, 'application/json'))
            self.assertIn('code', response.result)

    def test_columns_are_in_the_order_of_the_board(self):
        services.move_column(Actor(self.ana), self.done, position=0)
        columns = self.call('GET', f'/boards/{self.board.uuid}').result['columns']
        self.assertEqual([column['name'] for column in columns], ['Done', 'To do'])


class DuplicationTests(ApiTestCase):
    def setUp(self):
        self.assistant, self.key = self.create_assistant(scope=self.board)

    def test_a_card_is_copied_once_with_the_summaries_of_its_table(self):
        self.call('POST', f'/cards/{self.card.uuid}/table', {'columns': [
            {'name': 'Expense'}, {'name': 'Amount', 'type': 'number', 'decimal_places': 2, 'summary': 'sum'}]})
        table = self.call('GET', f'/cards/{self.card.uuid}/table').result
        self.call('POST', f'/tables/{table["uuid"]}/rows', {'rows': [{'Expense': 'Hotel', 'Amount': 5}]})
        path, headers = f'/cards/{self.card.uuid}/duplicate', {'Idempotency-Key': 'copy-1'}
        first, second = self.call('POST', path, **headers), self.call('POST', path, **headers)
        self.assertEqual((first.status_code, first.result['title']), (201, 'Write the texts (copy)'))
        self.assertEqual(first.result['uuid'], second.result['uuid'])
        self.assertEqual(first.result['table']['summaries']['Amount']['value'], '5.00')
        self.assertEqual(Card.objects.count(), 2)

    def test_boards_need_permission_in_the_organization(self):
        """Without access to the organization, the answer does not reveal that it exists."""
        for role, status in ((None, 404), ('read_only', 403), ('admin', 201)):
            if role:
                self.share(self.organization, self.assistant.user, role)
            with self.subTest(role=role):
                response = self.call('POST', f'/boards/{self.board.uuid}/duplicate', {})
                self.assertEqual(response.status_code, status)
        self.assertEqual([column['name'] for column in response.result['columns']], ['To do', 'Done'])
