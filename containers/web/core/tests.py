"""Update check: the notice, failures of the update server and the interval."""

import json
from datetime import timedelta
from unittest.mock import patch

import requests
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from core.management.commands.run_worker import Command
from core.models import UpdateCheck
from core.testing import BoardTestCase
from core.updates import check_updates


def answer(version='0.0012', status=200, content=None):
    response = requests.Response()
    response.status_code = status
    response._content = content or json.dumps({'current_version': version, 'update_available': True}).encode()
    return response


@override_settings(VERSION='0.0011')
class UpdateCheckTests(BoardTestCase):
    def setUp(self):
        self.client.force_login(self.ana)

    def check(self, **options):
        """Checks as if the interval had ended."""
        UpdateCheck.objects.update(next_check=None)
        with patch('core.updates.requests.get', **options):
            check_updates()

    def assert_notice(self, is_displayed):
        page = self.client.get(reverse('home'))
        self.assertContains(page, 'Version 0.0011')
        (self.assertContains if is_displayed else self.assertNotContains)(page, 'Update available')

    def test_a_newer_version_displays_the_notice_until_the_application_is_updated(self):
        self.assert_notice(False)
        self.check(return_value=answer('0.0012'))
        self.assert_notice(True)
        page = self.client.get(reverse('updates'))
        self.assertContains(page, 'New version: 0.0012')
        self.assertContains(page, 'app=boardtiller&amp;version=0.0011')
        with override_settings(VERSION='0.0012'):
            self.assertNotContains(self.client.get(reverse('home')), 'Update available')
            self.assertContains(self.client.get(reverse('updates')), 'BoardTiller is up to date.')

    def test_a_failure_hides_the_notice_and_does_not_stop_the_other_tasks(self):
        self.check(return_value=answer('0.0012'))
        failures = [
            {'side_effect': requests.ConnectionError('unreachable')}, {'side_effect': requests.Timeout()},
            {'return_value': answer(status=403)}, {'return_value': answer(content=b'<html>')},
            {'return_value': answer(content=b'[]')},
            {'return_value': answer('<script>')},
        ]
        for failure in failures:
            with self.subTest(failure=failure), self.assertLogs('core.updates', 'WARNING'):
                self.check(**failure)
                self.assertEqual(UpdateCheck.objects.get().latest_version, '')
        self.assert_notice(False)
        completed = []
        UpdateCheck.objects.update(next_check=None)
        with patch('core.updates.requests.get', side_effect=requests.ConnectionError('unreachable')), \
                patch('core.management.commands.run_worker.TASKS', [check_updates, lambda: completed.append(True)]), \
                patch('core.management.commands.run_worker.close_old_connections'), \
                self.assertLogs('core.updates', 'WARNING'):
            Command().run_tasks()
        self.assertEqual(completed, [True])

    def test_the_check_respects_the_interval(self):
        now = timezone.now()
        with patch('core.updates.requests.get', side_effect=lambda *args, **options: answer('0.0012')) as server, \
                patch('core.updates.timezone.now') as clock:
            for minutes, expected_calls in ((0, 1), (59, 1), (61, 2)):
                clock.return_value = now + timedelta(minutes=minutes)
                check_updates()
                self.assertEqual(server.call_count, expected_calls)
            server.side_effect = requests.ConnectionError('unreachable')
            with self.assertLogs('core.updates', 'WARNING'):
                for minutes, expected_calls in ((122, 3), (136, 3), (138, 4)):
                    clock.return_value = now + timedelta(minutes=minutes)
                    check_updates()
                    self.assertEqual(server.call_count, expected_calls)
        self.assertEqual(UpdateCheck.objects.count(), 1)
