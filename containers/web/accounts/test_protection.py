import json
from base64 import b64encode
from datetime import timedelta
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts import challenge
from accounts.models import SignInAttempt, User, UserSession
from core.testing import PASSWORD, BoardTestCase


class ChallengeTests(BoardTestCase):
    def setUp(self):
        self.enterContext(patch('accounts.challenge.MAX_NUMBER', 20))
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch('accounts.challenge.DISABLED_FILE', folder / 'disabled'))
        self.enterContext(patch(
            'accounts.challenge.challenge_is_disabled', side_effect=lambda: challenge.DISABLED_FILE.exists()))

    def solve(self, scope='sign_in', **changes):
        received = self.client.get(reverse('login_challenge', args=[scope])).json()
        number = next(
            number for number in range(received['maxnumber'])
            if sha256(f'{received["salt"]}{number}'.encode()).hexdigest() == received['challenge'])
        solution = {**received, 'number': number, **changes}
        return b64encode(json.dumps(solution).encode()).decode()

    def sign_in(self, altcha=''):
        self.client.logout()
        response = self.client.post(
            reverse('login'), {'username': 'ana', 'password': PASSWORD, 'altcha': altcha})
        return response.status_code == 302

    def test_each_solution_is_accepted_once(self):
        altcha = self.solve()
        self.assertTrue(self.sign_in(altcha))
        self.assertFalse(self.sign_in(altcha))
        self.assertTrue(self.sign_in(self.solve()))

    def test_missing_altered_and_swapped_solutions_are_refused(self):
        self.assertFalse(self.sign_in())
        for altcha in ('x', self.solve(number=21), self.solve(signature='0' * 64), self.solve('sign_up')):
            with self.subTest(altcha=altcha):
                self.assertFalse(self.sign_in(altcha))

    def test_expired_solution_is_refused(self):
        with patch('accounts.challenge.CHALLENGE_LIFETIME', timedelta(minutes=-1)):
            altcha = self.solve()
        self.assertFalse(self.sign_in(altcha))

    @override_settings(EMAILS_ENABLED=True)
    def test_every_form_requires_the_verification(self):
        values = {'username': 'carla', 'email': 'carla@example.com', 'password1': PASSWORD, 'password2': PASSWORD}
        response = self.client.post(reverse('sign_up'), values)
        self.assertContains(response, 'Browser verification failed')
        self.assertContains(response, 'carla@example.com')
        self.assertFalse(User.objects.filter(username='carla').exists())
        self.client.post(reverse('sign_up'), {**values, 'altcha': self.solve('sign_up')})
        self.assertTrue(User.objects.filter(username='carla').exists())
        self.assertContains(
            self.client.post(reverse('recover_password'), {'email': 'ana@example.com'}), 'Browser verification failed')

    def test_command_disables_and_enables_the_verification(self):
        call_command('disable_browser_verification', stdout=StringIO())
        self.assertTrue(self.sign_in())
        self.client.logout()
        self.assertContains(self.client.get(reverse('login')), 'Browser verification is temporarily disabled')
        call_command('disable_browser_verification', '--enable', stdout=StringIO())
        self.assertFalse(self.sign_in())


@override_settings(SIGN_IN_ATTEMPTS_PER_MINUTE=3, SIGN_IN_ATTEMPTS_PER_HOUR=4)
class AttemptTests(BoardTestCase):
    message = 'Too many attempts'

    def sign_in(self, password='wrong', address='192.0.2.10', **headers):
        self.client.logout()
        return self.client.post(
            reverse('login'), {'username': 'ana', 'password': password}, REMOTE_ADDR=address, headers=headers)

    def pass_minutes(self, minutes):
        for attempt in SignInAttempt.objects.all():
            SignInAttempt.objects.filter(uuid=attempt.uuid).update(created=attempt.created - timedelta(minutes=minutes))

    def test_minute_counts_every_attempt_and_refuses_the_correct_password(self):
        for password in ('wrong', PASSWORD, 'wrong'):
            self.assertNotContains(self.sign_in(password), self.message, status_code=302 if password == PASSWORD else 200)
        self.assertContains(self.sign_in(PASSWORD), self.message, status_code=429)
        self.assertNotContains(self.sign_in(address='192.0.2.11'), self.message)
        self.pass_minutes(2)
        self.assertEqual(self.sign_in(PASSWORD).status_code, 302)

    def test_hour_counts_only_failures_and_a_success_does_not_reset_it(self):
        for password in ('wrong', PASSWORD, 'wrong', PASSWORD, 'wrong', PASSWORD, 'wrong'):
            self.sign_in(password)
            self.pass_minutes(2)
        self.assertContains(self.sign_in(PASSWORD), self.message, status_code=429)
        self.pass_minutes(60)
        self.assertEqual(self.sign_in(PASSWORD).status_code, 302)

    @override_settings(EMAILS_ENABLED=True)
    def test_forms_share_the_limit(self):
        for number in range(3):
            self.sign_in()
        response = self.client.post(reverse('sign_up'), {'username': 'carla'}, REMOTE_ADDR='192.0.2.10')
        self.assertContains(response, self.message, status_code=429)

    def test_ipv6_addresses_of_the_same_network_count_together(self):
        for number in range(3):
            self.sign_in(address=f'2001:db8:0:1::{number + 1}')
        self.assertContains(self.sign_in(address='2001:db8:0:1:ffff::1'), self.message, status_code=429)
        self.assertNotContains(self.sign_in(address='2001:db8:0:2::1'), self.message)

    @override_settings(TRUSTED_PROXY_COUNT=0)
    def test_forged_proxy_header_does_not_change_the_address(self):
        for number in range(3):
            self.sign_in(x_forwarded_for=f'198.51.100.{number}')
        self.assertContains(self.sign_in(x_forwarded_for='198.51.100.9'), self.message, status_code=429)

    @override_settings(SIGN_IN_ATTEMPTS_PER_MINUTE=0, SIGN_IN_ATTEMPTS_PER_HOUR=0)
    def test_zero_disables_the_limits(self):
        for number in range(8):
            self.assertNotContains(self.sign_in(), self.message)


class SessionTests(BoardTestCase):
    def sign_in(self, username='ana', address='192.0.2.10'):
        client = Client(REMOTE_ADDR=address)
        client.post(reverse('login'), {'username': username, 'password': PASSWORD})
        client.get(reverse('home'))
        return client

    def test_account_page_lists_only_the_active_sessions_of_the_person(self):
        first, second = self.sign_in(), self.sign_in(address='192.0.2.11')
        self.sign_in('bruno', '192.0.2.12')
        page = first.get(reverse('preferences'))
        for address in ('192.0.2.10', '192.0.2.11'):
            self.assertContains(page, address)
        self.assertNotContains(page, '192.0.2.12')
        self.assertContains(page, 'This session', count=1)
        second.post(reverse('logout'))
        self.assertNotContains(first.get(reverse('preferences')), '192.0.2.11')

    def test_changing_the_password_ends_the_other_sessions(self):
        first, second = self.sign_in(), self.sign_in(address='192.0.2.11')
        signed_in_at = UserSession.objects.get(ip_address='192.0.2.10').signed_in_at
        first.post(reverse('change_password'), {
            'old_password': PASSWORD, 'new_password1': 'another-Pass-456', 'new_password2': 'another-Pass-456'})
        self.assertNotContains(first.get(reverse('preferences')), '192.0.2.11')
        self.assertEqual(second.get(reverse('home')).status_code, 302)
        self.assertEqual(UserSession.objects.get().signed_in_at, signed_in_at)

    def test_one_session_can_be_ended_only_by_its_person(self):
        first, second, other = self.sign_in(), self.sign_in(address='192.0.2.11'), self.sign_in('bruno', '192.0.2.12')
        address = reverse('session_end', args=[UserSession.objects.get(ip_address='192.0.2.11').uuid])
        other.post(address)
        self.assertEqual(second.get(reverse('home')).status_code, 200)
        first.post(address)
        self.assertEqual(second.get(reverse('home')).status_code, 302)
        first.post(reverse('session_end', args=[UserSession.objects.get(ip_address='192.0.2.10').uuid]))
        self.assertEqual(first.get(reverse('home')).status_code, 200)

    def test_use_renews_the_session(self):
        client = self.sign_in()
        key = client.session.session_key
        now = timezone.now()
        session = client.session
        session['signed_in_at'] = (now - timedelta(days=20)).isoformat()
        session.save()
        Session.objects.filter(session_key=key).update(expire_date=now + timedelta(days=10))
        UserSession.objects.update(last_activity=now - timedelta(hours=1))
        client.get(reverse('home'), headers={'X-Refresh-Version': '1'})
        self.assertEqual(Session.objects.get(session_key=key).expire_date, now + timedelta(days=10))
        response = client.get(reverse('home'))
        self.assertGreater(Session.objects.get(session_key=key).expire_date, now + timedelta(days=29))
        self.assertEqual(response.cookies['sessionid']['max-age'], 30 * 24 * 60 * 60)

    def test_automatic_refresh_is_not_an_activity(self):
        client = self.sign_in()
        before = timezone.now() - timedelta(minutes=5)
        UserSession.objects.update(last_activity=before)
        client.get(reverse('home'), headers={'X-Refresh-Version': 'x'})
        self.assertEqual(UserSession.objects.get().last_activity, before)
        client.get(reverse('home'))
        self.assertGreater(UserSession.objects.get().last_activity, before)

    @override_settings(TRUSTED_PROXY_COUNT=1)
    def test_address_comes_from_the_trusted_proxy(self):
        self.sign_in()
        client = self.sign_in(address='192.0.2.1')
        client.get(reverse('home'), headers={'X-Forwarded-For': '203.0.113.9, 198.51.100.7'})
        self.assertContains(client.get(
            reverse('preferences'), headers={'X-Forwarded-For': '198.51.100.7'}), '198.51.100.7')
        self.assertFalse(UserSession.objects.filter(ip_address='203.0.113.9').exists())
