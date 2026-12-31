from datetime import timedelta
from re import search
from unittest.mock import patch

from django.core import mail
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.emails import ADDRESS_LIMIT_PER_HOUR
from accounts.models import EmailRequest, User
from activity.models import ActivityEntry
from core.testing import PASSWORD, BoardTestCase

NEW_PASSWORD = 'another-Pass-456'


class ImmediateThread:
    def __init__(self, target, args):
        self.start = lambda: target(*args)


@override_settings(EMAILS_ENABLED=True, DEFAULT_FROM_EMAIL='boards@example.com')
class EmailTestCase(BoardTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        User.objects.filter(username__in=['ana', 'bruno']).update(email_verified_at=timezone.now())

    def setUp(self):
        self.enterContext(patch('accounts.emails.Thread', ImmediateThread))

    def post(self, url, **values):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(url, values)

    def sign_up(self, username='carla', email='carla@example.com'):
        return self.post(reverse('sign_up'), username=username, email=email, password1=PASSWORD, password2=PASSWORD)

    def sign_in(self, username, password=PASSWORD):
        return self.post(reverse('login'), username=username, password=password)

    def get_link(self, message=-1):
        return search(r'http://testserver(\S+)', mail.outbox[message].body).group(1)

    def forget_requests(self):
        """As if the time of the limits had passed."""
        EmailRequest.objects.all().delete()

    def is_signed_in(self):
        return self.client.get(reverse('home')).status_code == 200


class VerificationTests(EmailTestCase):
    def test_account_is_used_only_after_the_verification(self):
        self.assertRedirects(self.sign_up(), reverse('unverified_email'))
        self.assertEqual(mail.outbox[0].to, ['carla@example.com'])
        self.assertFalse(self.is_signed_in())
        self.assertRedirects(self.sign_in('carla'), reverse('unverified_email'))
        self.assertFalse(self.is_signed_in())
        link = self.get_link()
        self.client.get(link)
        self.assertIsNone(User.objects.get(username='carla').email_verified_at)
        self.post(link)
        self.assertIsNotNone(User.objects.get(username='carla').email_verified_at)
        self.assertTrue(self.is_signed_in())
        self.assertTrue(ActivityEntry.objects.filter(action='email_verified', user__username='carla').exists())

    def test_link_in_another_browser_does_not_sign_in(self):
        self.sign_up()
        self.client.logout()
        self.post(self.get_link())
        self.assertFalse(self.is_signed_in())

    def test_altered_and_expired_links_are_refused(self):
        self.sign_up()
        link = self.get_link()
        self.assertContains(self.client.get(link[:-3] + 'xx/'), 'Invalid or expired link')
        with override_settings(EMAIL_VERIFICATION_TIMEOUT=-1):
            self.post(link)
        self.assertIsNone(User.objects.get(username='carla').email_verified_at)

    def test_correcting_the_address_revokes_the_previous_link(self):
        self.sign_up()
        link = self.get_link()
        self.post(reverse('unverified_email'), email='right@example.com')
        self.assertEqual(mail.outbox[-1].to, ['right@example.com'])
        self.assertContains(self.client.get(link), 'Invalid or expired link')

    def test_address_of_another_account_is_not_revealed(self):
        response = self.sign_up(email='ANA@example.com')
        self.assertRedirects(response, reverse('unverified_email'))
        self.assertEqual(mail.outbox[0].subject, 'You already have a BoardTiller account')
        self.assertEqual(mail.outbox[0].to, ['ana@example.com'])

    def test_unverified_accounts_are_deleted_after_seven_days(self):
        self.sign_up()
        User.objects.filter(username='carla').update(created=timezone.now() - timedelta(days=8))
        User.objects.filter(username='ana').update(
            created=timezone.now() - timedelta(days=8), email_verified_at=None)
        self.sign_up('daniel', 'daniel@example.com')
        self.assertFalse(User.objects.filter(username='carla').exists())
        self.assertTrue(User.objects.filter(username='ana').exists())

    def test_boards_are_not_shared_with_unverified_accounts(self):
        self.sign_up()
        self.client.force_login(self.ana)
        self.assertContains(self.post(
            reverse('members', args=['board', self.board.uuid]), username='carla', role='editor'), 'User not found.')


class RecoveryTests(EmailTestCase):
    def recover(self, email='ana@example.com'):
        return self.post(reverse('recover_password'), email=email)

    def reset(self, link):
        return self.post(link, new_password1=NEW_PASSWORD, new_password2=NEW_PASSWORD)

    def test_new_password_ends_the_sessions(self):
        self.sign_in('ana')
        self.assertTrue(self.is_signed_in())
        self.recover()
        link = self.get_link()
        self.assertRedirects(self.reset(link), reverse('login'), fetch_redirect_response=False)
        self.assertFalse(self.is_signed_in())
        self.assertEqual(mail.outbox[-1].subject, 'Your password was changed')
        self.assertContains(self.client.get(link), 'Invalid or expired link')
        self.sign_in('ana', NEW_PASSWORD)
        self.assertTrue(self.is_signed_in())
        entry = ActivityEntry.objects.get(action='password_reset')
        self.assertEqual(entry.changes, [])

    def test_link_expires(self):
        self.recover()
        with override_settings(PASSWORD_RESET_TIMEOUT=-1):
            self.reset(self.get_link())
        self.assertTrue(User.objects.get(username='ana').check_password(PASSWORD))

    def test_unknown_address_receives_the_same_answer(self):
        known = self.recover()
        unknown = self.recover('nobody@example.com')
        self.assertEqual((known.status_code, known.url), (unknown.status_code, unknown.url))
        self.assertEqual(len(mail.outbox), 1)

    def test_limits_are_the_same_for_unknown_addresses(self):
        for address in ('ana@example.com', 'nobody@example.com'):
            self.recover(address)
            self.assertContains(self.recover(address), 'Too many messages requested')
            EmailRequest.objects.update(created=timezone.now() - timedelta(minutes=2))
        for number in range(ADDRESS_LIMIT_PER_HOUR):
            self.recover()
            EmailRequest.objects.update(created=timezone.now() - timedelta(minutes=2))
        self.assertContains(self.recover(), 'Too many messages requested')
        self.assertFalse(EmailRequest.objects.filter(address_hash__contains='ana').exists())


class ChangeOfAddressTests(EmailTestCase):
    def change(self, email='new@example.com', password=PASSWORD):
        return self.post(reverse('change_email'), email=email, password=password)

    def test_address_changes_after_the_verification(self):
        self.client.force_login(self.ana)
        self.assertContains(self.change(password='wrong'), 'Incorrect password.')
        self.change()
        self.ana.refresh_from_db()
        self.assertEqual((self.ana.email, self.ana.pending_email), ('ana@example.com', 'new@example.com'))
        self.post(self.get_link())
        self.ana.refresh_from_db()
        self.assertEqual((self.ana.email, self.ana.pending_email), ('new@example.com', ''))
        self.assertEqual(mail.outbox[-1].to, ['ana@example.com'])
        self.assertEqual(mail.outbox[-1].subject, 'Your email address was changed')

    def test_address_of_another_account_is_not_taken(self):
        self.client.force_login(self.ana)
        self.change('bruno@example.com')
        self.assertEqual(mail.outbox[-1].subject, 'You already have a BoardTiller account')
        self.assertEqual(User.objects.get(username='ana').email, 'ana@example.com')


@override_settings(EMAILS_ENABLED=False)
class WithoutServerTests(EmailTestCase):
    def test_accounts_work_without_emails(self):
        self.assertRedirects(self.sign_up(), reverse('home'))
        self.post(reverse('change_email'), email='new@example.com', password=PASSWORD)
        self.assertEqual(User.objects.get(username='carla').email, 'new@example.com')
        self.client.logout()
        self.assertNotContains(self.client.get(reverse('login')), 'Forgot password?')
        self.assertRedirects(self.client.get(reverse('recover_password')), reverse('login'))
        self.assertEqual(mail.outbox, [])


@override_settings(SIGN_UP_MODE='invite_only')
class ClosedSignUpTests(EmailTestCase):
    def test_nobody_creates_an_account_without_an_invitation(self):
        self.assertNotContains(self.client.get(reverse('login')), reverse('sign_up'))
        self.assertEqual(self.client.get(reverse('sign_up')).status_code, 403)
        self.assertEqual(self.sign_up().status_code, 403)
        self.assertFalse(User.objects.filter(username='carla').exists())

    def test_first_account_is_created_and_verified(self):
        User.objects.all().delete()
        self.assertContains(self.client.get(reverse('login')), reverse('sign_up'))
        self.assertRedirects(self.sign_up(), reverse('unverified_email'))
        self.assertFalse(self.is_signed_in())
        self.assertEqual(self.sign_up('daniel', 'daniel@example.com').status_code, 403)
        self.post(self.get_link())
        self.assertTrue(self.is_signed_in())
