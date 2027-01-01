from django.apps import apps
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse

from activity.models import ActivityEntry
from assistants.models import Assistant
from boards import services
from boards.models import Board, Card
from core.actor import Actor
from core.permissions import BOARDS_MANAGE, BOARDS_VIEW, CARDS_MANAGE, MEMBERS_MANAGE
from core.testing import BoardTestCase
from tenancy.access import TenantModel, user_can
from tenancy.models import Organization, RoleAssignment
from tenancy.services import delete_account, delete_organization, grant_role, revoke_role


class IsolationTests(BoardTestCase):
    """Bruno has an account of his own and no access to anything of Ana."""

    def get_urls(self):
        assistant, key = self.create_assistant()
        api_key = assistant.api_keys.get()
        pages = {
            'organization_detail': [self.organization.uuid], 'organization_manage': [self.organization.uuid],
            'organization_delete': [self.organization.uuid], 'board_detail': [self.board.uuid],
            'board_manage': [self.board.uuid], 'board_delete': [self.board.uuid],
            'board_archive': [self.board.uuid], 'label_list': [self.board.uuid],
            'label_manage': [self.board.uuid, self.label.uuid], 'label_delete': [self.label.uuid],
            'card_detail': [self.card.uuid], 'card_manage': [self.card.uuid], 'card_move': [self.card.uuid],
            'checklist_delete': [self.checklist.uuid], 'checklist_item_delete': [self.item.uuid],
            'comment_manage': [self.comment.uuid], 'comment_delete': [self.comment.uuid],
            'assistant_detail': [assistant.uuid], 'assistant_manage': [assistant.uuid],
            'assistant_delete': [assistant.uuid], 'api_key_create': [assistant.uuid],
            'api_key_revoke': [api_key.uuid],
        }
        actions = {
            'column_create': [self.board.uuid], 'column_update': [self.todo.uuid], 'column_move': [self.todo.uuid],
            'card_create': [self.todo.uuid], 'card_complete': [self.card.uuid],
            'checklist_create': [self.card.uuid], 'comment_create': [self.card.uuid],
            'checklist_item_create': [self.checklist.uuid], 'checklist_item_complete': [self.item.uuid],
        }
        page_urls = [reverse(name, args=args) for name, args in pages.items()]
        action_urls = [reverse(name, args=args) for name, args in actions.items()]
        page_urls += [
            reverse('members', args=['board', self.board.uuid]),
            reverse('members', args=['organization', self.organization.uuid]),
            reverse('leave', args=['board', self.board.uuid]),
            reverse('item_delete', args=['card', self.card.uuid]),
            reverse('history', args=['board', self.board.uuid]), reverse('history', args=['card', self.card.uuid]),
            reverse('history', args=['organization', self.organization.uuid]),
            reverse('history', args=['assistant', assistant.uuid]),
        ]
        action_urls += [
            reverse('item_archive', args=['card', self.card.uuid]),
            reverse('item_archive', args=['column', self.todo.uuid]),
            reverse('item_restore', args=['card', self.card.uuid]),
        ]
        return page_urls, action_urls

    def test_other_accounts_get_404_and_change_nothing(self):
        page_urls, action_urls = self.get_urls()
        self.client.force_login(self.bruno)
        entries = ActivityEntry.objects.count()
        for url in page_urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)
        for url in page_urls + action_urls:
            with self.subTest(url=url, method='post'):
                self.assertEqual(self.client.post(url, {'name': 'x', 'title': 'x', 'text': 'x'}).status_code, 404)
        self.assertEqual(ActivityEntry.objects.count(), entries)

    def test_anonymous_users_are_sent_to_sign_in(self):
        page_urls, action_urls = self.get_urls()
        for url in page_urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 302)

    def test_lists_do_not_show_other_accounts(self):
        self.client.force_login(self.bruno)
        self.assertNotContains(self.client.get(reverse('home')), 'Website')
        self.assertNotContains(self.client.get(reverse('activity_log')), 'Website')

    def test_every_tenant_model_is_empty_for_other_accounts(self):
        self.create_assistant(scope=self.board)
        for model in apps.get_models():
            if issubclass(model, TenantModel):
                with self.subTest(model=model.__name__):
                    owned = model.objects.filter(tenant=self.ana.tenant)
                    self.assertFalse(owned.accessible_by(self.bruno).exists())
                    self.assertFalse(owned.editable_by(self.bruno).exists())

    def test_card_cannot_move_to_the_board_of_another_account(self):
        board = services.create_board(Actor(self.bruno), Organization.objects.get(tenant=self.bruno.tenant), 'Other')
        column = services.create_column(Actor(self.bruno), board, 'To do')
        self.client.force_login(self.bruno)
        response = self.client.post(reverse('card_move', args=[self.card.uuid]), {'column': column.uuid})
        self.assertEqual(response.status_code, 404)
        self.share(self.board, self.bruno, 'editor')
        with self.assertRaises(ValidationError):
            services.move_card(Actor(self.bruno), self.card, column)

    def test_records_cannot_link_two_accounts(self):
        board = services.create_board(Actor(self.bruno), Organization.objects.get(tenant=self.bruno.tenant), 'Other')
        with self.assertRaises(ValueError):
            Card(tenant=board.tenant, column=self.todo, title='x').save()

    def test_superuser_status_gives_no_access(self):
        self.bruno.is_superuser = True
        self.bruno.is_staff = True
        self.bruno.save()
        self.client.force_login(self.bruno)
        self.assertEqual(self.client.get(reverse('board_detail', args=[self.board.uuid])).status_code, 404)


class RoleTests(BoardTestCase):
    def can(self, permission, target=None):
        return user_can(self.bruno, permission, target or self.board)

    def test_read_only_sees_but_does_not_change(self):
        self.share(self.board, self.bruno, 'read_only')
        self.client.force_login(self.bruno)
        self.assertContains(self.client.get(reverse('board_detail', args=[self.board.uuid])), 'Write the texts')
        self.assertEqual(self.client.get(reverse('card_detail', args=[self.card.uuid])).status_code, 200)
        self.assertEqual(self.client.get(reverse('card_manage', args=[self.card.uuid])).status_code, 403)
        for name, target in [('card_create', self.todo), ('comment_create', self.card), ('column_update', self.todo),
                             ('column_create', self.board), ('card_complete', self.card)]:
            with self.subTest(name=name):
                response = self.client.post(
                    reverse(name, args=[target.uuid]), {'title': 'x', 'text': 'x', 'name': 'x', 'completed': 'true'})
                self.assertEqual(response.status_code, 403)

    def test_editor_changes_content_but_not_the_board(self):
        self.share(self.board, self.bruno, 'editor')
        self.assertTrue(self.can(CARDS_MANAGE))
        self.assertFalse(self.can(BOARDS_MANAGE))
        self.client.force_login(self.bruno)
        self.client.post(reverse('card_create', args=[self.todo.uuid]), {'title': 'By Bruno'})
        self.assertTrue(Card.objects.filter(title='By Bruno', tenant=self.ana.tenant).exists())
        self.assertEqual(self.client.get(reverse('board_manage', args=[self.board.uuid])).status_code, 403)
        self.assertEqual(self.client.get(reverse('members', args=['board', self.board.uuid])).status_code, 403)

    def test_board_role_does_not_reach_other_boards_or_the_organization(self):
        other = services.create_board(Actor(self.ana), self.organization, 'Private')
        self.share(self.board, self.bruno, 'admin')
        self.assertTrue(self.can(MEMBERS_MANAGE))
        self.assertFalse(self.can(BOARDS_VIEW, other))
        self.assertFalse(Organization.objects.accessible_by(self.bruno).filter(uuid=self.organization.uuid).exists())

    def test_organization_role_reaches_every_board_including_new_ones(self):
        self.share(self.organization, self.bruno, 'read_only')
        other = services.create_board(Actor(self.ana), self.organization, 'Later')
        self.assertTrue(self.can(BOARDS_VIEW))
        self.assertTrue(self.can(BOARDS_VIEW, other))

    def test_highest_role_wins(self):
        self.share(self.organization, self.bruno, 'read_only')
        self.share(self.board, self.bruno, 'editor')
        self.assertTrue(self.can(CARDS_MANAGE))
        self.share(self.organization, self.bruno, 'admin')
        self.assertTrue(self.can(BOARDS_MANAGE))

    def test_board_role_that_adds_nothing_is_rejected(self):
        self.share(self.organization, self.bruno, 'editor')
        with self.assertRaises(ValidationError):
            self.share(self.board, self.bruno, 'read_only')

    def test_only_members_with_the_permission_can_share(self):
        self.share(self.board, self.bruno, 'editor')
        self.client.force_login(self.bruno)
        self.create_person('carla')
        url = reverse('members', args=['board', self.board.uuid])
        self.assertEqual(self.client.post(url, {'username': 'carla', 'role': 'editor'}).status_code, 403)
        self.assertEqual(RoleAssignment.objects.count(), 1)

    def test_losing_access_removes_the_person_from_the_cards(self):
        assignment = self.share(self.board, self.bruno, 'editor')
        services.update_card(Actor(self.ana), self.card, {'assignees': [self.bruno]})
        revoke_role(Actor(self.ana), self.board, assignment)
        self.assertFalse(self.card.assignees.exists())
        self.assertFalse(self.can(BOARDS_VIEW))

    def test_person_can_leave_a_board(self):
        self.share(self.board, self.bruno, 'read_only')
        self.client.force_login(self.bruno)
        self.client.post(reverse('leave', args=['board', self.board.uuid]))
        self.assertFalse(self.can(BOARDS_VIEW))

    def test_moving_a_board_keeps_only_the_roles_of_the_board(self):
        organization = Organization.objects.create(tenant=self.ana.tenant, name='Work')
        assistant, key = self.create_assistant(scope=self.board)
        other, key = self.create_assistant('Other', self.organization)
        self.share(self.organization, self.bruno, 'editor')
        services.update_board(Actor(self.ana), self.board, {'organization': organization})
        self.assertTrue(user_can(assistant.user, BOARDS_VIEW, self.board))
        self.assertFalse(user_can(other.user, BOARDS_VIEW, self.board))
        self.assertFalse(self.can(BOARDS_VIEW))


class AssistantAccessTests(BoardTestCase):
    def setUp(self):
        self.atlas = self.create_assistant()[0]
        self.hidden = self.create_assistant('Hidden')[0]

    def share_form(self, scope_type, scope, assistant):
        return self.client.post(
            reverse('members', args=[scope_type, scope.uuid]), {'assistant': assistant.uuid, 'role': 'editor'})

    def test_admin_shares_only_assistants_already_in_the_organization(self):
        self.share(self.organization, self.bruno, 'admin')
        other = services.create_board(Actor(self.ana), self.organization, 'Other')
        self.share(self.board, self.atlas.user, 'read_only')
        self.client.force_login(self.bruno)
        page = self.client.get(reverse('members', args=['board', other.uuid]))
        self.assertContains(page, 'Atlas')
        self.assertNotContains(page, 'Hidden')
        self.share_form('board', other, self.atlas)
        self.share_form('board', other, self.hidden)
        self.assertTrue(user_can(self.atlas.user, CARDS_MANAGE, other))
        self.assertFalse(user_can(self.hidden.user, BOARDS_VIEW, other))
        with self.assertRaises(ValidationError):
            grant_role(Actor(self.bruno), other, self.hidden.user, 'editor')

    def test_admin_does_not_manage_assistants_or_keys(self):
        self.share(self.organization, self.bruno, 'admin')
        self.share(self.organization, self.atlas.user, 'editor')
        self.client.force_login(self.bruno)
        self.assertNotContains(self.client.get(reverse('assistant_list')), 'Atlas')
        for name in ('assistant_detail', 'assistant_manage', 'assistant_delete', 'api_key_create'):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name, args=[self.atlas.uuid])).status_code, 404)
        self.assertContains(self.client.get(reverse('organization_detail', args=[self.organization.uuid])), 'Atlas')

    def test_assistants_of_another_account_cannot_be_shared(self):
        organization = Organization.objects.get(tenant=self.bruno.tenant)
        self.client.force_login(self.bruno)
        self.assertNotContains(self.client.get(reverse('members', args=['organization', organization.uuid])), 'Atlas')
        self.share_form('organization', organization, self.atlas)
        self.assertFalse(RoleAssignment.objects.exists())
        with self.assertRaises(ValidationError):
            grant_role(Actor(self.bruno), organization, self.atlas.user, 'editor')

    def test_sharing_page_separates_people_and_assistants(self):
        self.share(self.board, self.bruno, 'editor')
        self.client.force_login(self.ana)
        self.assertRedirects(
            self.share_form('board', self.board, self.atlas), reverse('members', args=['board', self.board.uuid]))
        context = self.client.get(reverse('members', args=['board', self.board.uuid])).context
        self.assertEqual([member['user'] for member in context['people']], [self.ana, self.bruno])
        self.assertEqual([member['user'] for member in context['assistants']], [self.atlas.user])


class AccountTests(BoardTestCase):
    def sign_up(self, username):
        return self.client.post(reverse('sign_up'), {
            'username': username, 'email': 'new@example.com', 'password1': 'long-Enough-42',
            'password2': 'long-Enough-42',
        })

    @override_settings(EMAILS_ENABLED=True)
    def test_sign_up_creates_a_regular_user_with_an_organization(self):
        self.assertRedirects(self.sign_up('Carla'), reverse('unverified_email'))
        organization = Organization.objects.get(tenant__owner__username='carla')
        self.assertEqual(organization.name, 'Personal')
        self.assertFalse(organization.tenant.owner.is_staff or organization.tenant.owner.is_superuser)

    @override_settings(EMAILS_ENABLED=True)
    def test_username_is_unique_regardless_of_case(self):
        self.assertContains(self.sign_up('ANA'), 'not available')

    def test_last_organization_cannot_be_deleted(self):
        with self.assertRaises(ValidationError):
            delete_organization(Actor(self.ana), self.organization)

    def test_deleting_an_organization_keeps_its_assistants(self):
        organization = Organization.objects.create(tenant=self.ana.tenant, name='Work')
        assistant, key = self.create_assistant(scope=self.organization)
        self.share(organization, assistant.user, 'editor')
        delete_organization(Actor(self.ana), self.organization)
        self.assertFalse(Board.objects.exists())
        self.assertTrue(user_can(assistant.user, CARDS_MANAGE, organization))

    def test_account_with_shared_content_cannot_be_deleted(self):
        assignment = self.share(self.board, self.bruno, 'read_only')
        with self.assertRaises(ValidationError):
            delete_account(Actor(self.ana), self.ana)
        revoke_role(Actor(self.ana), self.board, assignment)
        delete_account(Actor(self.ana), self.ana)
        self.assertFalse(Board.objects.exists())

    def test_assistant_keeps_working_after_its_creator_is_deleted(self):
        self.share(self.organization, self.bruno, 'admin')
        assistant, key = self.create_assistant(scope=self.board)
        Assistant.objects.filter(uuid=assistant.uuid).update(created_by=self.bruno)
        delete_account(Actor(self.bruno), self.bruno)
        assistant.refresh_from_db()
        self.assertIsNone(assistant.created_by)
        self.assertTrue(user_can(assistant.user, CARDS_MANAGE, self.board))
