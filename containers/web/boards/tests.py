from unittest.mock import patch

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import override_settings
from django.urls import reverse

from activity.models import ActivityEntry
from boards import services
from boards.models import BoardBackground, Card, Column
from boards.unsplash import UnsplashError
from core.actor import Actor
from core.exceptions import ConflictError
from core.markdown import render_markdown
from core.colors import SUGGESTION_ORDER
from core.testing import BoardTestCase
from tenancy.models import Organization


class CardTests(BoardTestCase):
    def setUp(self):
        self.actor = Actor(self.ana)
        self.second = services.create_card(self.actor, self.todo, 'Second')
        self.third = services.create_card(self.actor, self.todo, 'Third')

    def get_titles(self, column):
        return list(services.active_cards(column).values_list('title', flat=True))

    def test_move_within_and_between_columns(self):
        services.move_card(self.actor, self.third, self.todo, position=0)
        self.assertEqual(self.get_titles(self.todo), ['Third', 'Write the texts', 'Second'])
        services.move_card(self.actor, self.card, self.done)
        services.move_card(self.actor, self.second, self.done, before=self.card.uuid)
        self.assertEqual(self.get_titles(self.done), ['Second', 'Write the texts'])
        self.assertEqual(self.get_titles(self.todo), ['Third'])

    def test_outdated_version_is_rejected(self):
        services.update_card(self.actor, self.card, {'title': 'New'}, version=1)
        with self.assertRaises(ConflictError):
            services.update_card(self.actor, self.card, {'title': 'Newer'}, version=1)

    def test_conflict_in_the_form_keeps_the_text_and_requires_confirmation(self):
        services.update_card(self.actor, self.card, {'title': 'By someone else'})
        self.client.force_login(self.ana)
        url = reverse('card_manage', args=[self.card.uuid])
        values = {'title': 'Mine', 'description': '', 'version': 1}
        response = self.client.post(url, values)
        self.assertContains(response, 'Mine', status_code=409)
        self.card.refresh_from_db()
        self.assertEqual(self.card.title, 'By someone else')
        self.client.post(url, {**values, 'version': self.card.version})
        self.card.refresh_from_db()
        self.assertEqual(self.card.title, 'Mine')

    def test_archive_restore_and_delete(self):
        with self.assertRaises(ValidationError):
            services.delete_archived(self.actor, self.card)
        services.archive(self.actor, self.card)
        self.assertNotIn('Write the texts', self.get_titles(self.todo))
        with self.assertRaises(ValidationError):
            services.update_card(self.actor, self.card, {'title': 'x'})
        services.restore(self.actor, self.card)
        self.assertEqual(self.get_titles(self.todo)[-1], 'Write the texts')
        services.archive(self.actor, self.card)
        services.delete_archived(self.actor, self.card)
        self.assertFalse(Card.objects.filter(uuid=self.card.uuid).exists())

    def test_card_of_an_archived_column_is_read_only(self):
        services.archive(self.actor, self.todo)
        self.card.refresh_from_db()
        with self.assertRaises(ValidationError):
            services.create_comment(self.actor, self.card, 'x')

    def test_columns_are_reordered(self):
        services.move_column(self.actor, self.done, position=0)
        self.assertEqual(list(Column.objects.values_list('name', flat=True)), ['Done', 'To do'])

    def test_assignee_must_have_access(self):
        with self.assertRaises(ValidationError):
            services.update_card(self.actor, self.card, {'assignees': [self.bruno]})

    def test_dates_are_validated(self):
        with self.assertRaises(ValidationError):
            services.create_card(self.actor, self.todo, 'x', start_date='2027-02-02', due_date='2027-02-01')

    def test_only_the_author_edits_a_comment_and_an_admin_can_delete_it(self):
        self.share(self.board, self.bruno, 'editor')
        with self.assertRaises(ValidationError):
            services.update_comment(Actor(self.bruno), self.comment, 'x')
        with self.assertRaises(ValidationError):
            services.delete_comment(Actor(self.bruno), self.comment)
        comment = services.create_comment(Actor(self.bruno), self.card, 'By Bruno')
        services.delete_comment(self.actor, comment)

    def test_services_check_the_permission(self):
        self.share(self.board, self.bruno, 'read_only')
        with self.assertRaises(PermissionDenied):
            services.update_card(Actor(self.bruno), self.card, {'title': 'x'})


class ActivityTests(BoardTestCase):
    def test_changes_record_author_and_values(self):
        services.update_card(Actor(self.ana), self.card, {'title': 'New title'})
        entry = ActivityEntry.objects.filter(object_uuid=self.card.uuid).first()
        self.assertEqual(entry.user, self.ana)
        self.assertEqual(entry.changes, [
            {'field': 'title', 'label': 'Title', 'before': 'Write the texts', 'after': 'New title'}])

    def test_saving_without_changes_records_nothing(self):
        entries = ActivityEntry.objects.count()
        services.update_card(Actor(self.ana), self.card, {'title': self.card.title})
        self.assertEqual(ActivityEntry.objects.count(), entries)

    def test_card_history_includes_its_parts(self):
        self.client.force_login(self.ana)
        response = self.client.get(reverse('history', args=['card', self.card.uuid]))
        self.assertContains(response, 'First comment')
        self.assertContains(response, 'checklist')

    def test_board_history_hides_access_changes_from_regular_members(self):
        self.share(self.board, self.bruno, 'editor')
        url = reverse('history', args=['board', self.board.uuid])
        self.client.force_login(self.bruno)
        self.assertNotContains(self.client.get(url), 'gave')
        self.client.force_login(self.ana)
        self.assertContains(self.client.get(url), 'gave')

    def test_unknown_username_is_not_stored(self):
        self.client.post(reverse('login'), {'username': 'secret-typed-here', 'password': 'x'})
        entry = ActivityEntry.objects.filter(action='sign_in_failed').get()
        self.assertIsNone(entry.tenant)
        self.assertNotIn('secret', f'{entry.user_name}{entry.object_name}{entry.changes}')


class PageTests(BoardTestCase):
    def setUp(self):
        self.client.force_login(self.ana)

    def test_new_boards_suggest_a_color_not_used_in_the_organization(self):
        work = Organization.objects.create(tenant=self.ana.tenant, name='Work')
        actor = Actor(self.ana)
        for index, color in enumerate(SUGGESTION_ORDER):
            self.assertEqual(services.create_board(actor, work, f'Board {index}').color, color)
        services.create_board(actor, work, 'Selected', color='teal')
        self.assertEqual(services.suggest_color(work), 'orange')
        form = self.client.get(reverse('board_create'), {'organization': self.organization.uuid}).context['form']
        self.assertEqual(form.initial['color'], services.suggest_color(self.organization))

    def test_home_page_displays_the_background_of_each_board(self):
        services.set_background(Actor(self.ana), self.board, 'waves', seed=7)
        self.assertContains(self.client.get(reverse('home')), reverse('background_image', args=['waves', 7]))

    def test_board_refresh_answers_only_when_something_changed(self):
        url = reverse('board_detail', args=[self.board.uuid])
        content = self.client.get(url).content.decode()
        version = content.split('data-refresh-version="')[1].split('"')[0]
        since = content.split('data-refresh-since="')[1].split('"')[0]
        headers = {'X-Refresh-Version': version, 'X-Refresh-Since': since}
        self.assertEqual(self.client.get(url, headers=headers).status_code, 204)
        self.share(self.board, self.bruno, 'editor')
        services.create_card(Actor(self.bruno), self.todo, 'By Bruno')
        response = self.client.get(url, headers=headers)
        self.assertContains(response, 'By Bruno')
        self.assertNotIn('<html', response.content.decode())
        self.assertIn('bruno', response.headers['X-Refresh-Notice'])

    def test_expired_session_redirects_the_whole_page(self):
        self.client.logout()
        response = self.client.get(reverse('board_detail', args=[self.board.uuid]), headers={'HX-Request': 'true'})
        self.assertEqual(response.headers['HX-Redirect'], reverse('login'))

    def test_filters(self):
        services.create_card(Actor(self.ana), self.todo, 'Other card')
        url = reverse('board_detail', args=[self.board.uuid])
        # The title also appears in the recent activity, which is not filtered.
        tile = '<span class="card-tile-title">Other card</span>'
        self.assertNotContains(self.client.get(url, {'label': self.label.uuid}), tile, html=True)
        self.assertContains(self.client.get(url, {'q': 'other'}), tile, html=True)


    def test_markdown_is_safe(self):
        html = render_markdown('<script>x</script> [a](javascript:alert) ![i](http://example.com/i.png) **b**')
        self.assertNotIn('<script', html)
        self.assertNotIn('href="javascript', html)
        self.assertNotIn('<img', html)
        self.assertIn('<strong>b</strong>', html)

    def test_board_activity_is_visible_to_readers_without_access_changes(self):
        self.share(self.board, self.bruno, 'read_only')
        url = reverse('board_detail', args=[self.board.uuid])
        panels = {}
        for user in (self.ana, self.bruno):
            self.client.force_login(user)
            response = self.client.get(url)
            self.assertContains(response, 'id="activity-button"')
            panels[user.username] = response.content.decode().split('id="activity-panel"')[1].split('</aside>')[0]
        self.assertIn('created the card', panels['bruno'])
        self.assertNotIn('gave', panels['bruno'])
        self.assertIn('gave', panels['ana'])


PHOTO = {
    'id': 'photo-1', 'image_url': 'https://images.unsplash.com/photo-1?ixid=abc', 'description': 'Mountains',
    'thumbnail_url': 'https://images.unsplash.com/photo-1?ixid=abc&w=400', 'photographer_name': 'Jane Doe',
    'photographer_url': 'https://unsplash.com/@jane', 'download_url': 'https://api.unsplash.com/photos/photo-1/download',
}


@override_settings(UNSPLASH_ACCESS_KEY='test-access-key')
class BackgroundTests(BoardTestCase):
    def setUp(self):
        self.url = reverse('board_background', args=[self.board.uuid])
        self.board_url = reverse('board_detail', args=[self.board.uuid])
        self.client.force_login(self.ana)

    def test_only_people_who_manage_the_board_change_it(self):
        self.client.force_login(self.bruno)
        self.assertEqual(self.client.post(self.url, {'style': 'solid', 'color': 'red'}).status_code, 404)
        self.share(self.board, self.bruno, 'editor')
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, {'style': 'solid', 'color': 'red'}).status_code, 403)
        self.assertNotContains(self.client.get(self.board_url), self.url)
        self.assertFalse(BoardBackground.objects.exists())
        self.share(self.board, self.bruno, 'admin')
        self.client.post(self.url, {'style': 'solid', 'color': 'red'})
        self.assertEqual(BoardBackground.objects.get().color, 'red')

    def test_changes_are_recorded(self):
        self.client.post(self.url, {'style': 'solid', 'color': 'red'})
        self.client.post(self.url, {'style': 'waves', 'seed': 7})
        self.client.post(self.url, {'style': 'waves', 'seed': 7})
        self.client.post(self.url, {})
        entries = ActivityEntry.objects.filter(object_type='board', action='updated').order_by('created')
        self.assertEqual([entry.changes[0] for entry in entries], [
            {'field': 'background', 'label': 'Background', 'after': 'Red'},
            {'field': 'background', 'label': 'Background', 'before': 'Red', 'after': 'Waves'},
            {'field': 'background', 'label': 'Background', 'before': 'Waves'},
        ])
        self.assertFalse(BoardBackground.objects.exists())

    @patch('boards.unsplash.track_selection')
    @patch('boards.unsplash.get_photo', return_value=PHOTO)
    def test_photo_is_credited_and_reported(self, get_photo, track_selection):
        self.client.post(self.url, {'style': 'photo', 'photo': 'photo-1'})
        track_selection.assert_called_once_with(PHOTO)
        page = self.client.get(self.board_url)
        self.assertContains(page, 'https://images.unsplash.com/photo-1?ixid=abc&amp;')
        self.assertContains(page, 'Jane Doe')
        self.assertContains(page, 'https://unsplash.com/@jane')

    @patch('boards.unsplash.list_photos', return_value=([PHOTO], False))
    def test_access_key_is_never_displayed(self, list_photos):
        page = self.client.get(self.url, {'tab': 'photos'})
        self.assertContains(page, 'Jane Doe')
        self.assertNotContains(page, 'test-access-key')

    @patch('boards.unsplash.request_json')
    def test_without_a_key_only_the_included_backgrounds_are_available(self, request_json):
        with override_settings(UNSPLASH_ACCESS_KEY=''):
            page = self.client.get(self.url, {'tab': 'photos'})
            self.assertContains(page, 'Generated art')
            self.assertNotContains(page, f'href="{self.url}?tab=photos"')
            self.client.post(self.url, {'style': 'photo', 'photo': 'photo-1'})
        request_json.assert_not_called()
        self.assertFalse(BoardBackground.objects.exists())

    @patch('boards.unsplash.list_photos', side_effect=UnsplashError('Photos are unavailable.'))
    def test_unavailable_service_shows_a_message(self, list_photos):
        self.assertContains(self.client.get(self.url, {'tab': 'photos'}), 'Photos are unavailable.')
