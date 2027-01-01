from datetime import timedelta
from re import search
from unittest.mock import patch

from django.core import mail
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.emails import ADDRESS_LIMIT_PER_HOUR
from accounts.models import EmailRequest, SignInCode, User
from activity.models import ActivityEntry
from core.actor import Actor
from core.testing import PASSWORD, BoardTestCase
from tenancy.invitations import INVITATIONS_PER_DAY
from tenancy.models import Invitation, RoleAssignment
from tenancy.services import revoke_role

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
    def test_nobody_creates_an_account_and_the_existing_ones_work(self):
        self.assertContains(self.sign_up(), 'Sign-up is unavailable', status_code=403)
        self.assertFalse(User.objects.filter(username='carla').exists())
        User.objects.filter(username='ana').update(email_verified_at=None)
        self.assertRedirects(self.sign_in('ana'), reverse('home'))
        self.post(reverse('change_email'), email='new@example.com', password=PASSWORD)
        self.assertEqual(User.objects.get(username='ana').email, 'new@example.com')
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


@override_settings(SIGN_UP_MODE='invite_only')
class InvitationTests(EmailTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.ana)

    def invite(self, email='carla@example.com', role='editor', scope_type='board', scope=None):
        self.forget_requests()
        return self.post(
            reverse('member_invite', args=[scope_type, (scope or self.board).uuid]), email=email, role=role)

    def accept_with_new_account(self, link, username='carla', **values):
        self.client.logout()
        return self.post(link, username=username, password1=PASSWORD, password2=PASSWORD, **values)

    def get_role(self, username):
        return RoleAssignment.objects.filter(user__username=username).values_list('role', flat=True).first()

    def test_new_person_creates_a_verified_account_with_the_role(self):
        self.invite(role='read_only')
        self.assertEqual(mail.outbox[-1].to, ['carla@example.com'])
        link = self.get_link()
        response = self.accept_with_new_account(link, email='other@example.com')
        self.assertRedirects(response, reverse('board_detail', args=[self.board.uuid]))
        carla = User.objects.get(username='carla')
        self.assertEqual(carla.email, 'carla@example.com')
        self.assertIsNotNone(carla.email_verified_at)
        self.assertEqual(self.get_role('carla'), 'read_only')
        self.assertEqual(
            set(ActivityEntry.objects.filter(object_type='invitation').values_list('action', flat=True)),
            {'invited', 'accepted'})
        self.assertContains(self.client.get(link), 'Invalid or expired invitation')
        self.accept_with_new_account(link, 'daniel')
        self.assertFalse(User.objects.filter(username='daniel').exists())

    def test_existing_account_accepts_and_the_sender_sees_no_difference(self):
        unknown = self.invite()
        known = self.invite('bruno@example.com')
        self.assertEqual((known.status_code, known.url), (unknown.status_code, unknown.url))
        link = self.get_link()
        self.client.logout()
        self.assertContains(self.client.get(link), 'Sign in to continue')
        self.client.force_login(self.bruno)
        self.client.get(link)
        self.assertIsNone(self.get_role('bruno'))
        self.assertRedirects(self.post(link), reverse('board_detail', args=[self.board.uuid]))
        self.assertEqual(self.get_role('bruno'), 'editor')

    def test_accepting_never_lowers_a_role(self):
        self.share(self.board, self.bruno, 'admin')
        self.invite('bruno@example.com', 'read_only')
        link = self.get_link()
        self.client.force_login(self.bruno)
        self.post(link)
        self.assertEqual(self.get_role('bruno'), 'admin')

    def test_expired_and_canceled_invitations_are_refused(self):
        self.invite()
        link = self.get_link()
        Invitation.objects.update(sent_at=timezone.now() - timedelta(hours=25))
        self.accept_with_new_account(link)
        self.client.force_login(self.ana)
        self.forget_requests()
        invitation = Invitation.objects.get()
        self.post(reverse('invitation_resend', args=[invitation.uuid]))
        self.assertTrue(Invitation.objects.get().is_valid)
        self.post(reverse('invitation_cancel', args=[invitation.uuid]))
        self.accept_with_new_account(link)
        self.assertFalse(User.objects.filter(username='carla').exists())

    def test_invitation_is_refused_if_the_sender_lost_the_permission(self):
        assignment = self.share(self.board, self.bruno, 'admin')
        self.client.force_login(self.bruno)
        self.invite()
        revoke_role(Actor(self.ana), self.board, assignment)
        self.accept_with_new_account(self.get_link())
        self.assertFalse(User.objects.filter(username='carla').exists())

    def test_only_who_manages_the_members_can_use_the_invitations(self):
        self.invite()
        invitation = Invitation.objects.get()
        urls = [reverse(name, args=[invitation.uuid]) for name in ('invitation_resend', 'invitation_cancel')]
        self.client.force_login(self.bruno)
        self.assertEqual(self.invite('daniel@example.com').status_code, 404)
        for role, status in ((None, 404), ('editor', 404)):
            if role:
                self.share(self.board, self.bruno, role)
            for url in urls:
                self.assertEqual(self.post(url).status_code, status)
        self.assertEqual(self.invite('daniel@example.com').status_code, 403)
        self.assertEqual(Invitation.objects.count(), 1)
        self.assertNotContains(self.client.get(reverse('invitations')), 'carla@example.com')

    def test_invitation_without_a_board_only_creates_the_account(self):
        self.post(reverse('invitations'), email='carla@example.com')
        self.assertContains(self.client.get(reverse('invitations')), 'carla@example.com')
        self.assertRedirects(self.accept_with_new_account(self.get_link()), reverse('home'))
        self.assertIsNone(self.get_role('carla'))

    def test_daily_limit_also_counts_canceled_invitations(self):
        for number in range(INVITATIONS_PER_DAY):
            self.invite(f'person{number}@example.com')
            Invitation.objects.all().delete()
        self.assertContains(self.invite(), 'Daily limit of invitations reached')
        self.assertEqual(len(mail.outbox), INVITATIONS_PER_DAY)

    @override_settings(EMAILS_ENABLED=False)
    def test_invitations_require_the_email_server(self):
        self.assertEqual(self.client.get(reverse('invitations')).status_code, 404)
        self.assertNotContains(
            self.client.get(reverse('members', args=['board', self.board.uuid])), 'Invite by email')


@override_settings(EMAIL_2FA_ENABLED=True)
class SignInCodeTests(EmailTestCase):
    def get_code(self):
        return search(r'\n(\d{6})\n', mail.outbox[-1].body).group(1)

    def enter(self, code):
        return self.post(reverse('sign_in_code'), code=code)

    def get_wrong_code(self):
        return '000000' if self.get_code() != '000000' else '111111'

    def age_codes(self, minutes):
        SignInCode.objects.update(created=timezone.now() - timedelta(minutes=minutes))

    def test_code_is_required_after_the_password_and_used_once(self):
        target = reverse('board_detail', args=[self.board.uuid])
        response = self.post(reverse('login') + f'?next={target}', username='ana', password=PASSWORD, next=target)
        self.assertRedirects(response, reverse('sign_in_code'))
        self.assertEqual(mail.outbox[-1].to, ['ana@example.com'])
        self.assertFalse(self.is_signed_in())
        code = self.get_code()
        self.assertFalse(SignInCode.objects.filter(code_hash__contains=code).exists())
        self.assertRedirects(self.enter(f'{code[:3]} {code[3:]}'), target)
        self.client.logout()
        self.sign_in('ana')
        self.assertContains(self.enter(code), 'Expired code')
        self.assertFalse(self.is_signed_in())

    def test_code_requires_the_password_in_the_same_browser(self):
        self.sign_in('ana')
        code = self.get_code()
        self.client.logout()
        self.assertRedirects(self.enter(code), reverse('login'))
        self.sign_in('bruno')
        self.assertContains(self.enter(code), 'Invalid code')
        self.assertFalse(self.is_signed_in())

    def test_code_is_refused_after_five_failures_or_ten_minutes(self):
        self.sign_in('ana')
        code, wrong = self.get_code(), self.get_wrong_code()
        for number in range(4):
            self.assertContains(self.enter(wrong), 'Invalid code')
        self.assertRedirects(self.enter(wrong), reverse('login'))
        self.assertRedirects(self.enter(code), reverse('login'))
        self.assertEqual(ActivityEntry.objects.filter(action='code_refused').count(), 5)
        self.age_codes(2)
        self.sign_in('ana')
        code = self.get_code()
        self.age_codes(11)
        self.assertContains(self.enter(code), 'Expired code')
        self.assertFalse(self.is_signed_in())

    def test_resending_is_limited_and_replaces_the_code(self):
        self.sign_in('ana')
        first = self.get_code()
        self.post(reverse('sign_in_code'))
        self.assertEqual(len(mail.outbox), 1)
        self.age_codes(2)
        self.post(reverse('sign_in_code'))
        self.assertEqual(len(mail.outbox), 2)
        if first != self.get_code():
            self.assertContains(self.enter(first), 'Invalid code')
        self.enter(self.get_code())
        self.assertTrue(self.is_signed_in())

    def test_changing_the_password_cancels_the_sign_in(self):
        self.sign_in('ana')
        code = self.get_code()
        self.ana.set_password(NEW_PASSWORD)
        self.ana.save()
        self.assertRedirects(self.enter(code), reverse('login'))
