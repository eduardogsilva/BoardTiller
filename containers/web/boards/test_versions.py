from django.urls import reverse

from activity.models import ActivityEntry
from boards import services
from boards.versions import compare, get_versions
from core.actor import Actor
from core.testing import BoardTestCase


class VersionTests(BoardTestCase):
    def setUp(self):
        self.share(self.board, self.bruno, 'editor')
        services.update_card(Actor(self.ana), self.card, {'description': 'First text'})
        services.update_card(Actor(self.bruno), self.card, {'description': 'Second text'})
        services.update_card(Actor(self.ana), self.card, {'title': 'New title'})
        self.versions = get_versions(self.ana, self.card)
        self.url = reverse('card_version', args=[self.card.uuid, self.versions[1].uuid])

    def test_each_text_has_its_author(self):
        self.assertEqual([(version.user, version.text) for version in self.versions], [
            (self.bruno, 'Second text'), (self.ana, 'First text')])

    def test_restoring_creates_a_change_and_keeps_the_history(self):
        self.client.force_login(self.bruno)
        total = ActivityEntry.objects.count()
        self.assertContains(self.client.get(self.url), 'Restore this version')
        self.client.post(self.url)
        self.card.refresh_from_db()
        self.assertEqual(self.card.description, 'First text')
        self.assertEqual(ActivityEntry.objects.count(), total + 1)
        self.assertEqual(len(get_versions(self.ana, self.card)), 3)

    def test_access(self):
        bruno_role = self.board.role_assignments.get(user=self.bruno)
        bruno_role.role = 'read_only'
        bruno_role.save()
        self.client.force_login(self.bruno)
        self.assertNotContains(self.client.get(self.url), 'Restore this version')
        self.assertEqual(self.client.post(self.url).status_code, 403)
        bruno_role.delete()
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.client.force_login(self.ana)
        other = services.create_card(Actor(self.ana), self.todo, 'Other')
        self.assertEqual(
            self.client.get(reverse('card_version', args=[other.uuid, self.versions[0].uuid])).status_code, 404)

    def test_comparison_marks_lines_and_words(self):
        blocks = compare('Same\nOld word here\nGone', 'Same\nNew word here')
        self.assertEqual([block['kind'] for block in blocks], ['equal', 'removed', 'added'])
        self.assertIn((True, 'Old'), blocks[1]['parts'])
        self.assertIn((True, 'New'), blocks[2]['parts'])
        self.assertEqual(compare('', 'Text'), [{'kind': 'added', 'parts': [(False, 'Text')]}])
