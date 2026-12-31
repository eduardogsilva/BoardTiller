import json
from base64 import b64encode
from datetime import timedelta
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from accounts import challenge
from accounts.models import User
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

    def test_every_form_requires_the_verification(self):
        values = {'username': 'carla', 'email': 'carla@example.com', 'password1': PASSWORD, 'password2': PASSWORD}
        response = self.client.post(reverse('sign_up'), values)
        self.assertContains(response, 'Browser verification failed')
        self.assertContains(response, 'carla@example.com')
        self.assertFalse(User.objects.filter(username='carla').exists())
        self.client.post(reverse('sign_up'), {**values, 'altcha': self.solve('sign_up')})
        self.assertTrue(User.objects.filter(username='carla').exists())
        with self.settings(EMAILS_ENABLED=True):
            User.objects.update(email_verified_at=timezone.now())
            self.client.logout()
            self.assertContains(
                self.client.post(reverse('recover_password'), {'email': 'ana@example.com'}),
                'Browser verification failed')

    def test_command_disables_and_enables_the_verification(self):
        call_command('disable_browser_verification', stdout=StringIO())
        self.assertTrue(self.sign_in())
        self.client.logout()
        self.assertContains(self.client.get(reverse('login')), 'Browser verification is temporarily disabled')
        call_command('disable_browser_verification', '--enable', stdout=StringIO())
        self.assertFalse(self.sign_in())
