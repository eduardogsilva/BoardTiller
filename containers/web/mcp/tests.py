import base64
import json
from datetime import timedelta
from hashlib import sha256
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from activity.models import ActivityEntry
from assistants.models import ApiKey
from boards import services as board_services
from boards.models import Card
from core.actor import Actor
from core.testing import PASSWORD, BoardTestCase
from mcp import clients
from mcp.models import Client, Connection
from mcp.protocol import CURRENT_VERSION
from mcp.tools import TOOLS
from tenancy.models import Organization

VERIFIER = 'v' * 50
CHALLENGE = base64.urlsafe_b64encode(sha256(VERIFIER.encode()).digest()).decode().rstrip('=')
CALLBACK = 'https://ai.example.com/callback'


class McpTestCase(BoardTestCase):
    def setUp(self):
        self.assistant, self.key = self.create_assistant(scope=self.board)

    def send(self, method, params=None, token=None, version=CURRENT_VERSION, message_id=1, headers=None):
        params = dict(params or {})
        sent = {'Authorization': f'Bearer {token or self.key}'}
        if version == CURRENT_VERSION:
            params['_meta'] = {
                'io.modelcontextprotocol/protocolVersion': version, 'io.modelcontextprotocol/clientCapabilities': {}}
            sent.update({'MCP-Protocol-Version': version, 'Mcp-Method': method})
            if method == 'tools/call':
                sent['Mcp-Name'] = params['name']
        elif version:
            sent['MCP-Protocol-Version'] = version
        message = {'jsonrpc': '2.0', 'method': method, 'params': params}
        if message_id is not None:
            message['id'] = message_id
        response = self.client.post(
            '/mcp', json.dumps(message), content_type='application/json', headers={**sent, **(headers or {})})
        response.result = json.loads(response.content) if response.content else None
        return response

    def call_tool(self, name, token=None, /, **arguments):
        """The decoded answer, or the text of an error."""
        result = self.send('tools/call', {'name': name, 'arguments': arguments}, token).result['result']
        text = result['content'][0]['text']
        return text if result['isError'] else (json.loads(text) if text != 'Done.' else text)


class ProtocolTests(McpTestCase):
    def test_current_version(self):
        discovered = self.send('server/discover').result['result']
        self.assertIn(CURRENT_VERSION, discovered['supportedVersions'])
        self.assertEqual(discovered['resultType'], 'complete')
        tools = self.send('tools/list').result['result']
        self.assertEqual([tool['name'] for tool in tools['tools']], list(TOOLS))
        self.assertIn('ttlMs', tools)
        self.assertEqual(self.send('initialize').status_code, 404)

    def test_earlier_versions(self):
        response = self.send('initialize', {'protocolVersion': '2025-06-18'}, version=None)
        self.assertEqual(response.result['result']['protocolVersion'], '2025-06-18')
        self.assertEqual(
            self.send('initialize', {'protocolVersion': '2020-01-01'}, version=None).result['result'][
                'protocolVersion'], '2025-11-25')
        self.assertEqual(
            self.send('notifications/initialized', version='2025-06-18', message_id=None).status_code, 202)
        self.assertEqual(self.send('ping', version='2025-06-18').result['result'], {})
        self.assertNotIn('resultType', self.send('tools/list', version='2025-06-18').result['result'])

    def test_invalid_requests(self):
        self.assertEqual(self.send('tools/list', version='1900-01-01').result['error']['code'], -32022)
        self.assertEqual(self.send('tools/list', headers={'Mcp-Method': 'ping'}).result['error']['code'], -32020)
        response = self.send('tools/call', {'name': 'missing'})
        self.assertEqual((response.status_code, response.result['error']['code']), (400, -32602))
        authorization = {'Authorization': f'Bearer {self.key}'}
        for content, code in [('{', -32700), ('[]', -32600), ('{"jsonrpc": "2.0"}', -32600)]:
            with self.subTest(content=content):
                response = self.client.post('/mcp', content, content_type='application/json', headers=authorization)
                self.assertEqual((response.status_code, response.json()['error']['code']), (400, code))
        self.assertEqual(self.client.get('/mcp', headers=authorization).status_code, 405)

    def test_credentials_are_required(self):
        response = self.send('tools/list', token='bt_wrong')
        self.assertEqual(response.status_code, 401)
        self.assertIn('/.well-known/oauth-protected-resource/mcp', response['WWW-Authenticate'])
        ApiKey.objects.update(revoked_at=timezone.now())
        self.assertEqual(self.send('tools/list').status_code, 401)
        self.client.force_login(self.ana)
        self.assertEqual(self.client.post('/mcp', '{}', content_type='application/json').status_code, 401)

    def test_pages_of_other_sites_are_refused(self):
        self.assertEqual(self.send('tools/list', headers={'Origin': 'https://evil.example.com'}).status_code, 403)
        self.assertEqual(self.send('tools/list', headers={'Origin': 'http://testserver'}).status_code, 200)

    @override_settings(API_CHANGES_PER_MINUTE=1)
    def test_limit_of_changes(self):
        self.assertEqual(self.call_tool('create_comment', card=str(self.card.uuid), text='One')['text'], 'One')
        self.assertIn('Try again', self.call_tool('create_comment', card=str(self.card.uuid), text='Two'))
        self.assertEqual(self.call_tool('get_me')['name'], 'Atlas')


class ToolTests(McpTestCase):
    def test_arguments_never_conflict(self):
        for tool in TOOLS.values():
            with self.subTest(tool=tool.name):
                payload = set(tool.payload_model.model_fields) if tool.payload_model else set()
                self.assertFalse(payload & set(tool.argument_model.model_fields))
                schema = tool.describe()['inputSchema']
                self.assertLessEqual(set(schema.get('required', [])), set(schema['properties']))
                self.assertNotIn('uuid', schema['properties'])

    def test_work_on_a_card(self):
        board = self.call_tool('get_board', board=self.call_tool('list_boards')[0]['uuid'])
        card = self.call_tool('create_card', column=board['columns'][0]['uuid'], title='From MCP')
        card = self.call_tool('update_card', card=card['uuid'], version=card['version'], description='**Text**')
        self.assertEqual(card['description'], '**Text**')
        self.call_tool('move_card', card=card['uuid'], column=str(self.done.uuid))
        self.assertEqual(Card.objects.get(uuid=card['uuid']).column, self.done)
        entry = ActivityEntry.objects.filter(object_uuid=card['uuid']).first()
        self.assertEqual((entry.user, entry.origin, entry.api_key_name), (self.assistant.user, 'api', 'Main'))
        comment = self.call_tool('create_comment', card=card['uuid'], text='Done')
        self.assertEqual(self.call_tool('delete_comment', comment=comment['uuid']), 'Done.')

    def test_errors_are_explained(self):
        self.assertIn('version', self.call_tool('update_card', card=str(self.card.uuid), title='x'))
        self.assertIn('Current version', self.call_tool('update_card', card=str(self.card.uuid), version=99, title='x'))
        self.assertIn('other', self.call_tool('get_me', other=1))
        self.assertIn('card', self.call_tool('get_card', card='not-a-uuid'))

    def test_repeated_creation(self):
        values = {'column': str(self.todo.uuid), 'title': 'Once', 'idempotency_key': 'a'}
        first = self.call_tool('create_card', **values)
        self.assertEqual(self.call_tool('create_card', **values)['uuid'], first['uuid'])
        self.assertIn('already used', self.call_tool('create_card', **{**values, 'title': 'Other'}))

    def test_isolation_and_roles(self):
        hidden = board_services.create_board(Actor(self.bruno), Organization.objects.get(tenant=self.bruno.tenant), 'Hidden')
        private = board_services.create_board(Actor(self.ana), self.organization, 'Private')
        for board in (hidden, private):
            self.assertIn('does not exist', self.call_tool('get_board', board=str(board.uuid)))
            self.assertIn('does not exist', self.call_tool('create_column', board=str(board.uuid), name='x'))
        reader, key = self.create_assistant('Reader', self.board, 'read_only')
        self.assertIn('does not allow', self.call_tool('create_card', key, column=str(self.todo.uuid), title='x'))


class ConnectionTests(McpTestCase):
    def setUp(self):
        super().setUp()
        self.application = Client.objects.create(client_id='app', name='Example AI', redirect_uris=[CALLBACK])
        self.client.login(username='ana', password=PASSWORD)

    def get_address(self, **values):
        return reverse('mcp_authorize') + '?' + urlencode({
            'response_type': 'code', 'client_id': 'app', 'redirect_uri': CALLBACK, 'state': 'abc',
            'code_challenge': CHALLENGE, 'code_challenge_method': 'S256', 'resource': 'http://testserver/mcp', **values})

    def read_return(self, response):
        self.assertEqual(response.status_code, 302)
        return {name: values[0] for name, values in parse_qs(urlsplit(response['Location']).query).items()}

    def get_code(self):
        response = self.client.post(self.get_address(), {'assistant': str(self.assistant.uuid)})
        self.assertTrue(response['Location'].startswith(CALLBACK + '?'))
        return self.read_return(response)['code']

    def exchange(self, **values):
        return self.client.post(reverse('mcp_token'), {
            'grant_type': 'authorization_code', 'client_id': 'app', 'redirect_uri': CALLBACK,
            'code_verifier': VERIFIER, **values})

    def refresh(self, token):
        return self.client.post(
            reverse('mcp_token'), {'grant_type': 'refresh_token', 'client_id': 'app', 'refresh_token': token})

    def test_complete_connection(self):
        resource = self.client.get('/.well-known/oauth-protected-resource/mcp').json()
        self.assertEqual(resource['resource'], 'http://testserver/mcp')
        metadata = self.client.get('/.well-known/oauth-authorization-server').json()
        self.assertEqual(metadata['issuer'], resource['authorization_servers'][0])
        self.assertContains(self.client.get(self.get_address()), 'Example AI')
        values = self.read_return(self.client.post(self.get_address(), {'assistant': str(self.assistant.uuid)}))
        self.assertEqual((values['state'], values['iss']), ('abc', metadata['issuer']))
        tokens = self.exchange(code=values['code']).json()
        self.assertEqual(self.call_tool('get_me', tokens['access_token'])['name'], 'Atlas')
        self.assertEqual(
            self.client.get('/api/v1/me', headers={'Authorization': f'Bearer {tokens["access_token"]}'}).status_code, 401)
        page = self.client.get(reverse('assistant_detail', args=[self.assistant.uuid]))
        self.assertContains(page, 'Example AI')
        connection = Connection.objects.get()
        self.assertNotIn(tokens['access_token'], str(vars(connection)))
        self.client.post(reverse('connection_revoke', args=[connection.uuid]))
        self.assertEqual(self.send('tools/list', token=tokens['access_token']).status_code, 401)
        self.assertEqual(self.refresh(tokens['refresh_token']).status_code, 400)
        self.assertEqual(
            list(ActivityEntry.objects.filter(object_type='connection').values_list('action', flat=True)),
            ['revoked', 'connected'])

    def test_codes_are_protected(self):
        for values in [{'code_verifier': 'wrong'}, {'client_id': 'other'}, {'redirect_uri': CALLBACK + '/x'}]:
            with self.subTest(values=values):
                self.assertEqual(self.exchange(code=self.get_code(), **values).json(), {'error': 'invalid_grant'})
        code = self.get_code()
        Connection.objects.update(code_expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.exchange(code=code).status_code, 400)

    def test_repeated_code_ends_the_connection(self):
        code = self.get_code()
        access_token = self.exchange(code=code).json()['access_token']
        self.assertEqual(self.exchange(code=code).status_code, 400)
        self.assertEqual(self.send('tools/list', token=access_token).status_code, 401)

    def test_renewal(self):
        first = self.exchange(code=self.get_code()).json()
        Connection.objects.update(access_expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.send('tools/list', token=first['access_token']).status_code, 401)
        second = self.refresh(first['refresh_token']).json()
        self.assertEqual(self.send('tools/list', token=second['access_token']).status_code, 200)
        Connection.objects.update(refreshed_at=timezone.now() - timedelta(minutes=5))
        self.assertEqual(self.refresh(first['refresh_token']).status_code, 400)
        self.assertEqual(self.send('tools/list', token=second['access_token']).status_code, 401)

    def test_unused_connection_expires(self):
        tokens = self.exchange(code=self.get_code()).json()
        Connection.objects.update(refreshed_at=timezone.now() - timedelta(days=91))
        self.assertEqual(self.refresh(tokens['refresh_token']).status_code, 400)

    def test_invalid_requests(self):
        for values in [{'client_id': 'unknown'}, {'redirect_uri': 'https://evil.example.com/'}]:
            with self.subTest(values=values):
                self.assertEqual(self.client.get(self.get_address(**values)).status_code, 400)
        for values, error in [
            ({'code_challenge_method': 'plain'}, 'invalid_request'), ({'response_type': 'token'},
                                                                     'unsupported_response_type'),
            ({'resource': 'https://other.example.com/mcp'}, 'invalid_target'),
        ]:
            with self.subTest(values=values):
                self.assertEqual(self.read_return(self.client.get(self.get_address(**values)))['error'], error)
        cancelled = self.client.post(self.get_address(), {'cancel': '1'})
        self.assertEqual(self.read_return(cancelled)['error'], 'access_denied')

    def test_only_the_owner_connects_an_assistant(self):
        self.client.login(username='bruno', password=PASSWORD)
        response = self.client.post(self.get_address(), {'assistant': str(self.assistant.uuid)})
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, str(self.assistant))
        self.assertFalse(Connection.objects.exists())
        self.client.login(username='ana', password=PASSWORD)
        self.exchange(code=self.get_code())
        connection = Connection.objects.get()
        self.client.login(username='bruno', password=PASSWORD)
        self.assertEqual(self.client.post(reverse('connection_revoke', args=[connection.uuid])).status_code, 404)
        self.client.logout()
        self.assertIn('/sign-in/?next=', self.client.get(self.get_address())['Location'])


class ClientTests(McpTestCase):
    def register(self, **values):
        return self.client.post(
            reverse('mcp_register'), json.dumps({'client_name': 'Example', **values}), content_type='application/json')

    def test_registration(self):
        response = self.register(redirect_uris=['http://localhost:3000/callback'])
        self.assertEqual(response.status_code, 201)
        client = Client.objects.get(client_id=response.json()['client_id'])
        self.assertTrue(clients.accepts_redirect_uri(client, 'http://localhost:5555/callback'))
        self.assertFalse(clients.accepts_redirect_uri(client, 'http://localhost:5555/other'))
        for uri in ['javascript:alert(1)', 'http://example.com/', 'https://a.example.com/#x', 'https://x y/', 5]:
            with self.subTest(uri=uri):
                self.assertEqual(self.register(redirect_uris=[uri]).status_code, 400)
        self.assertEqual(self.register().status_code, 400)
        with override_settings(API_INVALID_KEYS_PER_MINUTE=1):
            self.register(redirect_uris=[CALLBACK])
            self.assertEqual(self.register(redirect_uris=[CALLBACK]).status_code, 429)

    def test_metadata_document(self):
        address = 'https://ai.example.com/client.json'
        document = {'client_id': address, 'client_name': 'Example', 'redirect_uris': [CALLBACK]}
        with patch('mcp.clients.fetch_document', return_value=document) as fetch:
            self.assertEqual(clients.find_client(address).name, 'Example')
            clients.find_client(address)
            self.assertEqual(fetch.call_count, 1)
            with self.assertRaises(clients.ClientError):
                clients.find_client('https://other.example.com/client.json')


class DocumentAddressTests(SimpleTestCase):
    def test_internal_addresses_are_never_contacted(self):
        for address in ['127.0.0.1', '10.0.0.5', '169.254.169.254', '::1', '::ffff:10.0.0.5', '224.0.0.1']:
            found = [(0, 0, 0, '', (address, 443))]
            with self.subTest(address=address), patch('mcp.clients.socket.getaddrinfo', return_value=found), patch(
                    'mcp.clients.socket.create_connection') as connect:
                with self.assertRaises(clients.ClientError):
                    clients.fetch_document('https://ai.example.com/client.json')
                connect.assert_not_called()

    def test_document_addresses(self):
        for address in ['http://a.example.com/x', 'https://a.example.com/', 'https://u@a.example.com/x',
                        'https://a.example.com:8443/x', 'app']:
            with self.subTest(address=address):
                self.assertFalse(clients.is_document_address(address))
