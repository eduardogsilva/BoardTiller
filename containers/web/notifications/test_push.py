"""The push services are simulated: the messages are decrypted with the keys of a fictitious device."""

import json
from datetime import timedelta
from unittest.mock import Mock, patch

import http_ece
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from django.contrib.sessions.models import Session
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from core.testing import PASSWORD
from notifications import push
from notifications.models import Notification, NotificationSettings, PushDevice
from notifications.tests import NotificationTestCase

ADDRESS = 'https://fcm.googleapis.com/fcm/send/device'
AUTH_SECRET = b'0123456789abcdef'


class PushTestCase(NotificationTestCase):
    def setUp(self):
        super().setUp()
        self.device_key = ec.generate_private_key(ec.SECP256R1())
        self.sent = []
        self.status = 201
        self.enterContext(patch.dict(push.signatures, clear=True))
        self.enterContext(patch.object(
            push, 'load_private_key', return_value=ec.generate_private_key(ec.SECP256R1())))
        self.enterContext(patch.object(push.requests, 'post', self.receive))
        # Sent at once, in the same connection, instead of in another thread.
        self.enterContext(patch.object(push.executor, 'submit', lambda function, *args: function(*args)))
        self.enterContext(patch.object(push, 'connection', Mock()))

    def receive(self, address, data, headers, **options):
        content = http_ece.decrypt(
            data, private_key=self.device_key, auth_secret=AUTH_SECRET, version='aes128gcm')
        self.sent.append({
            'address': address, 'message': json.loads(content)['notification'], 'size': len(data),
            'headers': headers, 'options': options})
        return Mock(status_code=self.status)

    def sign_in(self, user, language='en'):
        client = Client(HTTP_ACCEPT_LANGUAGE=language)
        client.post(reverse('login'), {'username': user.username, 'password': PASSWORD})
        return client

    def register(self, client, address=ADDRESS, is_new=True, **changes):
        key = self.device_key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        return client.post(reverse('device_register'), {
            'endpoint': address, 'public_key': push.encode(key), 'auth_secret': push.encode(AUTH_SECRET),
            'is_new': '1' if is_new else '', **changes})

    def notify(self):
        """Ana assigns the card to Bruno, who did not have it."""
        self.assign(is_notified=False)
        with self.captureOnCommitCallbacks(execute=True):
            self.assign(self.bruno)


class DeliveryTests(PushTestCase):
    def test_notification_is_encrypted_and_signed_for_the_device(self):
        self.register(self.sign_in(self.bruno))
        self.notify()
        [sent] = self.sent
        self.assertEqual(sent['address'], ADDRESS)
        self.assertEqual(sent['message']['title'], self.board.name)
        self.assertIn(self.card.title, sent['message']['body'])
        self.assertTrue(sent['message']['navigate'].endswith(reverse('card_detail', args=[self.card.uuid])))
        self.assertTrue(sent['headers']['Authorization'].startswith('vapid t='))
        self.assertIs(sent['options']['allow_redirects'], False)
        self.assertIsNotNone(PushDevice.objects.get().delivered_at)

    def test_text_uses_the_language_of_the_browser(self):
        self.register(self.sign_in(self.bruno, language='pt-br'))
        self.notify()
        self.assertIn('atribuiu', self.sent[0]['message']['body'])

    def test_disabled_type_is_not_sent(self):
        self.register(self.sign_in(self.bruno))
        NotificationSettings.objects.create(user=self.bruno, browser=[])
        self.notify()
        self.assertEqual(self.sent, [])

    def test_access_removed_before_the_delivery(self):
        self.register(self.sign_in(self.bruno))
        self.assign(self.bruno)
        notification = Notification.objects.get(user=self.bruno)
        self.remove_access()
        push.send_notification(notification.uuid)
        self.assertEqual(self.sent, [])

    def test_long_text_fits_the_limit_of_the_services(self):
        self.register(self.sign_in(self.bruno))
        push.deliver(PushDevice.objects.get(), push.build_message('\u00e9' * 500, '\u00e9' * 5000, '/', 'tag', 1))
        self.assertLess(self.sent[0]['size'], 4096)

    def test_device_refused_by_the_service(self):
        self.register(self.sign_in(self.bruno))
        self.status = 500
        with self.assertLogs('notifications.push', 'WARNING') as logs:
            self.notify()
        self.assertNotIn(ADDRESS, ''.join(logs.output))
        self.assertTrue(PushDevice.objects.exists())
        self.status = 410
        self.notify()
        self.assertFalse(PushDevice.objects.exists())


class DeviceTests(PushTestCase):
    def test_only_the_push_services_are_accepted(self):
        client = self.sign_in(self.bruno)
        for address in (
                'http://fcm.googleapis.com/a', 'https://192.0.2.1/a', 'https://example.com/fcm.googleapis.com',
                'https://fcm.googleapis.com.example.com/a', 'https://fcm.googleapis.com:8443/a',
                'https://fcm.googleapis.com@example.com/a', 'https://examplepush.apple.com/a', ''):
            with self.subTest(address=address):
                self.assertEqual(self.register(client, address).status_code, 400)
        self.assertEqual(self.register(client, public_key='AAAA').status_code, 400)
        self.assertEqual(self.register(client, auth_secret='AAAA').status_code, 400)
        self.assertFalse(PushDevice.objects.exists())

    def test_removed_device_returns_only_by_the_person(self):
        client = self.sign_in(self.bruno)
        self.register(client)
        client.post(reverse('device_remove', args=[PushDevice.objects.get().uuid]))
        self.notify()
        self.assertEqual(self.sent, [])
        self.assertIs(self.register(client, is_new=False).json()['is_enabled'], False)
        self.assertIs(self.register(client).json()['is_enabled'], True)
        self.notify()
        self.assertEqual(len(self.sent), 1)

    def test_signing_out_removes_the_device(self):
        client = self.sign_in(self.bruno)
        self.register(client)
        client.post(reverse('logout'))
        self.assertFalse(PushDevice.objects.exists())

    def test_changing_the_password_removes_the_devices(self):
        client, phone = self.sign_in(self.bruno), self.sign_in(self.bruno)
        self.register(phone)
        client.post(reverse('change_password'), {
            'old_password': PASSWORD, 'new_password1': 'another-Pass-456', 'new_password2': 'another-Pass-456'})
        self.assertFalse(PushDevice.objects.exists())

    def test_expired_session_receives_nothing(self):
        self.register(self.sign_in(self.bruno))
        Session.objects.update(expire_date=timezone.now() - timedelta(minutes=1))
        self.notify()
        self.assertEqual(self.sent, [])

    def test_people_do_not_reach_the_devices_of_each_other(self):
        ana, bruno = self.sign_in(self.ana), self.sign_in(self.bruno)
        self.register(bruno)
        device = PushDevice.objects.get()
        self.assertEqual(ana.post(reverse('device_remove', args=[device.uuid])).status_code, 404)
        self.assertIs(ana.post(reverse('device_test')).json()['is_sent'], False)
        ana.post(reverse('device_disable'))
        self.assertEqual(ana.get(reverse('notification_settings')).context['devices'].count(), 0)
        self.assertIsNone(PushDevice.objects.get().removed_at)
        # The same browser, now used by another person.
        self.register(ana)
        self.assertEqual(PushDevice.objects.get().user, self.ana)

    def test_oldest_devices_exceed_the_limit(self):
        for number in range(push.MAX_DEVICES + 1):
            self.register(self.sign_in(self.bruno), f'{ADDRESS}-{number}')
        addresses = set(PushDevice.objects.values_list('endpoint', flat=True))
        self.assertEqual(len(addresses), push.MAX_DEVICES)
        self.assertNotIn(f'{ADDRESS}-0', addresses)
