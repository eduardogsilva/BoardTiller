import hashlib
import hmac
import json
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from activity.models import ActivityEntry
from api.api import api
from api.models import IdempotentRequest
from api.tests import ApiTestCase
from boards import services as board_services
from boards.models import Card
from core.actor import Actor
from integrations import services, webhooks
from integrations.catalog import ROUTES, BoardPermission, ColumnAction, WebhookEvent
from integrations.models import ColumnGrant, Integration, IntegrationRequest, WebhookDelivery
from integrations.notices import notify_expiring_keys
from notifications.models import Notification
from tenancy import transfers
from tenancy.models import OwnershipTransfer


class IntegrationTestCase(ApiTestCase):
    def setUp(self):
        self.actor = Actor(self.ana)

    def create_integration(self, grants, permissions=(), **values):
        integration, self.key = services.save_integration(self.actor, self.board, None, **{
            'name': 'Site form', 'color': 'blue', 'description': '', 'expires_at': None, 'allowed_addresses': [],
            'permissions': list(permissions), 'grants': grants, **values})
        return integration


class IntegrationAccessTests(IntegrationTestCase):
    def test_a_key_that_only_creates_reads_nothing_and_does_not_duplicate(self):
        self.create_integration({self.todo: ['create']})
        path = f'/columns/{self.todo.uuid}/cards'
        first = self.call('POST', path, {'title': 'Contact'}, **{'Idempotency-Key': 'contact-1'})
        again = self.call('POST', path, {'title': 'Contact'}, **{'Idempotency-Key': 'contact-1'})
        card = Card.objects.get(title='Contact')
        self.assertEqual(first.status_code, 201)
        self.assertEqual(first.result, {'uuid': str(card.uuid)})
        self.assertEqual(again.result, first.result)
        for method, address, body in [
            ('GET', '/boards', None), ('GET', '/cards', None), ('GET', f'/cards/{card.uuid}', None),
            ('PATCH', f'/cards/{card.uuid}', {'version': 1, 'title': 'x'}),
            ('POST', f'/cards/{card.uuid}/comments', {'text': 'x'}),
            ('POST', path, {'title': 'x', 'assignees': [str(self.ana.uuid)]}),
        ]:
            with self.subTest(method=method, address=address):
                self.assertEqual(self.call(method, address, body).status_code, 403)
        other = board_services.create_board(self.actor, self.organization, 'Other')
        column = board_services.create_column(self.actor, other, 'To do')
        for refused in (self.done, column):
            self.assertEqual(self.call('POST', f'/columns/{refused.uuid}/cards', {'title': 'x'}).status_code, 404)
        entry = ActivityEntry.objects.get(object_uuid=card.uuid, action='created')
        self.assertEqual((entry.user_name, entry.origin), ('Site form', 'api'))

    def test_requests_outside_the_list_are_refused(self):
        self.create_integration(
            {self.todo: ColumnAction.values, self.done: ColumnAction.values}, BoardPermission.values)
        # An address that exists, but not as an item of the board. The listed requests get past the permissions.
        unknown = str(self.ana.uuid)
        found = set()
        for prefix, router in api._routers:
            for path, view in router.path_operations.items():
                for method in {method for operation in view.operations for method in operation.methods}:
                    route = (method, path.strip('/'))
                    found.add(route)
                    response = self.call(method, path.replace('{uuid}', unknown), None if method == 'GET' else {})
                    with self.subTest(route=route):
                        if route in ROUTES:
                            self.assertNotEqual(response.status_code, 403)
                        else:
                            self.assertEqual(response.status_code, 403)
        self.assertLess(set(ROUTES), found)
        response = self.client.post(
            '/mcp', json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}), content_type='application/json',
            headers={'Authorization': f'Bearer {self.key}'})
        self.assertEqual(response.status_code, 401)

    def test_moves_and_hidden_columns_follow_the_grid(self):
        self.create_integration(
            {self.todo: ['read', 'move_out'], self.done: ['move_in']}, [BoardPermission.BOARD_READ])
        hidden = board_services.create_card(self.actor, self.done, 'Secret')
        board = self.call('GET', f'/boards/{self.board.uuid}')
        self.assertContains(board, self.card.title)
        self.assertNotContains(board, 'Secret')
        self.assertEqual(self.call('GET', '/cards?search=Secret').result['total'], 0)
        self.assertEqual(self.call('GET', f'/cards/{hidden.uuid}').status_code, 404)
        self.assertEqual(
            self.call('PATCH', f'/cards/{self.card.uuid}', {'version': 1, 'title': 'x'}).status_code, 403)
        address = f'/cards/{self.card.uuid}/move'
        same_column = self.call('POST', address, {'column': str(self.todo.uuid), 'position': 0})
        self.assertEqual(same_column.status_code, 403)
        moved = self.call('POST', address, {'column': str(self.done.uuid)})
        self.assertEqual((moved.status_code, moved.result), (200, {'uuid': str(self.card.uuid)}))
        self.card.refresh_from_db()
        self.assertEqual(self.card.column, self.done)
        self.assertEqual(self.call('POST', address, {'column': str(self.todo.uuid)}).status_code, 404)

    def test_expired_replaced_and_revoked_keys_and_other_addresses_are_refused(self):
        integration = self.create_integration({self.todo: ['read']})
        self.assertEqual(self.call('GET', '/cards').status_code, 200)
        Integration.objects.update(allowed_addresses=['192.0.2.0/24'])
        self.assertEqual(self.call('GET', '/cards').status_code, 403)
        Integration.objects.update(allowed_addresses=['127.0.0.0/8'])
        self.assertEqual(self.call('GET', '/cards').status_code, 200)
        Integration.objects.update(expires_at=timezone.localdate() - timedelta(days=1))
        self.assertEqual(self.call('GET', '/cards').status_code, 401)
        Integration.objects.update(expires_at=None)
        integration, new_key = services.replace_key(self.actor, integration)
        self.assertEqual(self.call('GET', '/cards').status_code, 401)
        self.assertEqual(self.call('GET', '/cards', key=new_key).status_code, 200)
        services.revoke_integration(self.actor, integration)
        self.assertEqual(self.call('GET', '/cards', key=new_key).status_code, 401)


class IntegrationManagementTests(IntegrationTestCase):
    def test_only_administrators_of_the_board_manage_integrations(self):
        integration = self.create_integration({self.todo: ['read']})
        pages = [reverse(name, args=[integration.uuid]) for name in (
            'integration_detail', 'integration_manage', 'integration_delete', 'integration_requests',
            'integration_key_replace', 'integration_revoke', 'integration_webhook')]
        pages += [
            reverse('integration_create', args=[self.board.uuid]),
            reverse('history', args=['integration', integration.uuid])]
        revoke = reverse('integration_revoke', args=[integration.uuid])
        self.client.force_login(self.bruno)
        for page in pages:
            with self.subTest(page=page, role=None):
                self.assertEqual(self.client.get(page).status_code, 404)
        self.assertEqual(self.client.post(revoke).status_code, 404)
        self.share(self.board, self.bruno, 'editor')
        for page in pages:
            with self.subTest(page=page, role='editor'):
                self.assertIn(self.client.get(page).status_code, (403, 404))
        self.assertIn(self.client.post(revoke).status_code, (403, 404))
        integration.refresh_from_db()
        self.assertIsNone(integration.revoked_at)
        self.share(self.board, self.bruno, 'admin')
        for page in pages:
            with self.subTest(page=page, role='admin'):
                self.assertEqual(self.client.get(page).status_code, 200)
        self.client.post(revoke)
        integration.refresh_from_db()
        self.assertIsNotNone(integration.revoked_at)

    def test_notices_reach_only_administrators_and_do_not_repeat(self):
        self.share(self.board, self.bruno, 'editor')
        self.create_integration({self.todo: ['read']}, expires_at=timezone.localdate() + timedelta(days=3))
        for _attempt in range(2):
            notify_expiring_keys()
        self.call('GET', '/cards')
        self.assertFalse(Notification.objects.filter(message='new_address').exists())
        for address in ('192.0.2.10', '192.0.2.11'):
            with patch('integrations.keys.get_client_ip', return_value=address):
                self.call('GET', '/cards')
        for _attempt in range(25):
            self.call('GET', '/boards')
        notices = Notification.objects.filter(kind='integration')
        self.assertEqual(
            sorted(notices.values_list('message', flat=True)), ['expiring', 'many_refused', 'new_address'])
        self.assertEqual({notice.user for notice in notices}, {self.ana})

    def test_transfer_revokes_the_key_and_deletion_removes_everything(self):
        integration = self.create_integration({self.todo: ['create']})
        services.save_webhook(self.actor, integration, 'https://example.com/hook', WebhookEvent.values)
        self.call('POST', f'/columns/{self.todo.uuid}/cards', {'title': 'x'}, **{'Idempotency-Key': 'contact-1'})
        transfer = OwnershipTransfer.objects.create(
            tenant=self.ana.tenant, organization=self.organization, recipient=self.bruno)
        transfers.accept_transfer(Actor(self.bruno), transfer)
        integration.refresh_from_db()
        self.assertIsNotNone(integration.revoked_at)
        self.assertEqual((integration.webhook_url, integration.webhook_secret), ('', ''))
        self.assertEqual(self.call('GET', '/me').status_code, 401)
        self.assertEqual(integration.tenant, self.bruno.tenant)
        for model in (ColumnGrant, IntegrationRequest, IdempotentRequest):
            with self.subTest(model=model.__name__):
                self.assertEqual({item.tenant for item in model.objects.all()}, {self.bruno.tenant})
        self.board.refresh_from_db()
        board_services.delete_board(Actor(self.bruno), self.board)
        self.assertFalse(Integration.objects.exists())
        self.assertFalse(get_user_model().objects.filter(kind='integration').exists())


class WebhookTests(IntegrationTestCase):
    def send_pending(self, answer):
        """Brings the next attempts forward. Returns the requests sent."""
        sent = []

        def post(url, body, headers):
            sent.append((url, body, headers))
            return answer

        WebhookDelivery.objects.filter(status='pending').update(next_attempt_at=timezone.now())
        with patch('integrations.webhooks.post', post):
            webhooks.send_pending()
        return sent

    def test_deliveries_are_signed_repeated_and_sent_only_to_public_addresses(self):
        integration = self.create_integration({self.todo: ['read']})
        secret = services.save_webhook(
            self.actor, integration, 'https://example.com/hook', [WebhookEvent.MENTIONED])
        hidden = board_services.create_card(self.actor, self.done, 'Secret')
        board_services.create_comment(self.actor, hidden, 'Hello @Site form')
        self.assertFalse(WebhookDelivery.objects.exists())

        board_services.create_comment(self.actor, self.card, 'Hello @Site form')
        [(url, body, headers)] = self.send_pending(204)
        signed = headers['X-BoardTiller-Timestamp'].encode() + b'.' + body
        self.assertEqual(
            headers['X-BoardTiller-Signature'],
            'sha256=' + hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest())
        content = json.loads(body)
        self.assertEqual((content['event'], content['card']['uuid']), ('card.mentioned', str(self.card.uuid)))
        self.assertEqual(WebhookDelivery.objects.get().status, 'delivered')
        self.assertEqual(self.send_pending(204), [])

        board_services.create_comment(self.actor, self.card, 'Again @Site form')
        attempts = len(webhooks.RETRY_DELAYS) + 1
        self.assertEqual(sum(len(self.send_pending(500)) for _attempt in range(attempts + 2)), attempts)
        self.assertEqual(WebhookDelivery.objects.filter(status='failed').count(), 1)
        self.assertEqual(Notification.objects.filter(message='webhook_failed').count(), 1)

        for address in ('https://127.0.0.1/', 'https://10.0.0.1/', 'https://localhost/'):
            with self.subTest(address=address), self.assertRaises(webhooks.ClientError):
                webhooks.post(address, b'', {})
