"""Shared data for the tests: two accounts, with a complete board in the first one."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from assistants.services import create_api_key, save_assistant
from boards import services
from core.actor import Actor
from tenancy.models import Organization
from tenancy.services import create_account, grant_role

PASSWORD = 'test-only-Pass-123'


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'], EMAILS_ENABLED=False,
                   SIGN_UP_MODE='open', EMAIL_2FA_ENABLED=False, SIGN_IN_ATTEMPTS_PER_MINUTE=0,
                   SIGN_IN_ATTEMPTS_PER_HOUR=0, API_REQUESTS_PER_MINUTE=0, API_CHANGES_PER_MINUTE=0,
                   API_INVALID_KEYS_PER_MINUTE=0)
class BoardTestCase(TestCase):
    @classmethod
    def setUpClass(cls):
        """The browser verification has its own tests."""
        super().setUpClass()
        cls.enterClassContext(patch('accounts.challenge.challenge_is_disabled', return_value=True))

    @classmethod
    def setUpTestData(cls):
        cls.ana = cls.create_person('ana')
        cls.bruno = cls.create_person('bruno')
        cls.organization = Organization.objects.get(tenant=cls.ana.tenant)
        actor = Actor(cls.ana)
        cls.board = services.create_board(actor, cls.organization, 'Website', color='blue')
        cls.todo = services.create_column(actor, cls.board, 'To do')
        cls.done = services.create_column(actor, cls.board, 'Done')
        cls.label = services.save_label(actor, cls.board, None, 'Urgent', 'red')
        cls.card = services.create_card(actor, cls.todo, 'Write the texts', labels=[cls.label])
        cls.checklist = services.create_checklist(actor, cls.card, 'Pages')
        cls.item = services.create_checklist_item(actor, cls.checklist, 'Home')
        cls.comment = services.create_comment(actor, cls.card, 'First comment')

    @staticmethod
    def create_person(username):
        user = get_user_model().objects.create_user(username, f'{username}@example.com', PASSWORD)
        create_account(Actor(user), user)
        return user

    def share(self, scope, user, role):
        return grant_role(Actor(scope.tenant.owner), scope, user, role)

    def create_assistant(self, name='Atlas', scope=None, role='editor'):
        """An assistant of the first organization and its full API key."""
        actor = Actor(self.ana)
        assistant = save_assistant(actor, self.organization, None, name, 'blue', 'Test assistant')
        if scope:
            self.share(scope, assistant.user, role)
        return assistant, create_api_key(actor, assistant, 'Main', None)[1]
