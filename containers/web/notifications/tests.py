from datetime import timedelta
from unittest.mock import patch

from django.core import mail
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from boards import services
from boards.models import Card
from core.actor import Actor
from core.testing import BoardTestCase
from notifications.emails import send_summaries
from notifications.models import Kind, MutedBoard, Notification, NotificationSettings
from notifications.services import find_mentions, notify_due_cards
from tenancy.models import RoleAssignment


class NotificationTestCase(BoardTestCase):
    def setUp(self):
        self.share(self.board, self.bruno, 'editor')
        Notification.objects.all().delete()

    def get_card(self):
        return Card.objects.get(uuid=self.card.uuid)

    def get_kinds(self, user):
        return list(Notification.objects.filter(user=user).order_by('created').values_list('kind', flat=True))

    def assign(self, *users, is_notified=True):
        services.update_card(Actor(self.ana), self.get_card(), {'assignees': list(users)})
        if not is_notified:
            Notification.objects.all().delete()

    def comment_as(self, user, text):
        return services.create_comment(Actor(user), self.get_card(), text)

    def remove_access(self):
        RoleAssignment.objects.filter(user=self.bruno).delete()

    def get_status(self, user, **parameters):
        self.client.force_login(user)
        return self.client.get(reverse('notification_status'), parameters).json()


class NotificationTests(NotificationTestCase):
    def test_assignment_notifies_only_the_new_assignee(self):
        self.assign(self.bruno)
        self.assertEqual(self.get_kinds(self.bruno), [Kind.ASSIGNED])
        self.assertEqual(self.get_kinds(self.ana), [])

    def test_comment_notifies_followers_but_not_the_author(self):
        self.assign(self.ana, self.bruno, is_notified=False)
        self.comment_as(self.bruno, 'Done')
        self.assertEqual(self.get_kinds(self.ana), [Kind.COMMENT])
        self.assertEqual(self.get_kinds(self.bruno), [])

    def test_mention_reaches_who_does_not_follow_the_card(self):
        comment = self.comment_as(self.ana, 'Please check, @bruno.')
        self.assertEqual(self.get_kinds(self.bruno), [Kind.MENTION])
        services.update_comment(Actor(self.ana), comment, 'Please check it, @bruno.')
        self.assertEqual(Notification.objects.get(user=self.bruno).total, 1)

    def test_mention_matches_whole_names(self):
        self.assertEqual(find_mentions('@brunox mail@bruno', [self.bruno]), set())
        self.assertEqual(find_mentions('(@Bruno)', [self.bruno]), {self.bruno})

    def test_changes_in_sequence_share_one_notification(self):
        self.assign(self.bruno, is_notified=False)
        for title in ('One', 'Two', 'Three'):
            services.update_card(Actor(self.ana), self.get_card(), {'title': title})
        self.assertEqual(Notification.objects.get(user=self.bruno).total, 3)

    def test_checklist_change_notifies_followers(self):
        self.assign(self.bruno, is_notified=False)
        services.create_checklist_item(Actor(self.ana), self.checklist, 'About')
        self.assertEqual(self.get_kinds(self.bruno), [Kind.CHANGE])

    def test_muted_board_and_assistants_receive_nothing(self):
        assistant, _key = self.create_assistant(scope=self.board)
        MutedBoard.objects.create(user=self.bruno, board=self.board)
        self.assign(self.bruno, assistant.user)
        self.assertFalse(Notification.objects.exists())

    def test_removed_access_hides_notifications(self):
        self.assign(self.bruno)
        self.remove_access()
        self.assertEqual(self.get_status(self.bruno), {'unread': 0})
        self.assertNotContains(self.client.get(reverse('notification_list')), self.card.title)

    def test_notifications_of_others_are_not_listed(self):
        self.assign(self.bruno)
        self.assertEqual(self.get_status(self.ana), {'unread': 0})

    def test_opening_the_card_marks_as_read(self):
        self.assign(self.bruno)
        self.assertEqual(self.get_status(self.bruno)['unread'], 1)
        self.client.get(reverse('card_detail', args=[self.card.uuid]))
        self.assertEqual(self.get_status(self.bruno)['unread'], 0)

    def test_status_returns_only_what_is_new_for_the_browser(self):
        self.assign(self.bruno)
        Notification.objects.update(updated=timezone.now() - timedelta(seconds=30))
        first = self.get_status(self.bruno, after='')
        self.assertEqual(first['notices'], [])
        before = (timezone.now() - timedelta(minutes=1)).isoformat()
        self.assertEqual(len(self.get_status(self.bruno, after=before)['notices']), 1)
        self.assertEqual(self.get_status(self.bruno, after=first['cursor'])['notices'], [])

    def test_settings_choose_the_types(self):
        self.client.force_login(self.bruno)
        self.client.post(reverse('notification_settings'), {'bell': ['mention']})
        self.assertEqual(NotificationSettings.objects.get(user=self.bruno).bell, ['mention'])
        self.assign(self.bruno)
        self.assertEqual(self.get_status(self.bruno)['unread'], 0)

    def test_board_without_access_cannot_be_muted(self):
        self.remove_access()
        self.client.force_login(self.bruno)
        self.assertEqual(self.client.post(reverse('board_mute', args=[self.board.uuid])).status_code, 404)


class DueDateTests(NotificationTestCase):
    def run_at(self, hour, **values):
        self.assign(self.bruno, is_notified=False)
        Card.objects.filter(uuid=self.card.uuid).update(due_date=timezone.localdate(), **values)
        moment = timezone.localtime().replace(hour=hour)
        with patch('notifications.services.timezone.now', return_value=moment):
            notify_due_cards()
            notify_due_cards()

    def test_notifies_once(self):
        self.run_at(9)
        self.assertEqual(self.get_kinds(self.bruno), [Kind.DUE])

    def test_waits_for_the_morning(self):
        self.run_at(5)
        self.assertEqual(self.get_kinds(self.bruno), [])

    def test_completed_card_is_ignored(self):
        self.run_at(9, completed=True)
        self.assertEqual(self.get_kinds(self.bruno), [])


@override_settings(EMAILS_ENABLED=True, NOTIFICATION_EMAIL_HOURS=6)
class SummaryTests(NotificationTestCase):
    def setUp(self):
        super().setUp()
        self.bruno.email_verified_at = timezone.now()
        self.bruno.save()
        self.comment_as(self.ana, '@bruno <b>look</b>')

    def send_after(self, hours):
        Notification.objects.update(created=timezone.now() - timedelta(hours=hours))
        send_summaries()
        return len(mail.outbox)

    def test_waits_for_the_interval_and_sends_once(self):
        self.assertEqual(self.send_after(5), 0)
        self.assertEqual(self.send_after(7), 1)
        self.assertEqual(self.send_after(7), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, [self.bruno.email])
        self.assertIn(self.card.title, message.body)
        self.assertNotIn('<b>look', message.alternatives[0][0])

    def test_disabled_emails(self):
        NotificationSettings.objects.create(user=self.bruno, emails_enabled=False)
        self.assertEqual(self.send_after(7), 0)

    def test_read_notification_is_not_sent(self):
        Notification.objects.update(read_at=timezone.now())
        self.assertEqual(self.send_after(7), 0)

    def test_removed_access_is_not_sent(self):
        self.remove_access()
        self.assertEqual(self.send_after(7), 0)
