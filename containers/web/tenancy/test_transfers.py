from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.apps import apps
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import Http404
from django.test import RequestFactory, override_settings
from django.urls import reverse
from django.utils import timezone

from activity.models import ActivityEntry
from boards import attachments, scrum, services
from boards.models import Attachment, Board, Card
from core.actor import Actor
from core.permissions import BOARDS_VIEW, ORGANIZATIONS_TRANSFER
from core.testing import BoardTestCase
from tenancy import transfers
from tenancy.access import TenantModel, user_can
from tenancy.models import Organization, OwnershipTransfer
from tenancy.services import save_organization


class TransferTests(BoardTestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.enterContext(override_settings(ATTACHMENTS_ROOT=self.folder))
        self.actor, self.recipient = Actor(self.ana), Actor(self.bruno)

    def request_transfer(self):
        return transfers.request_transfer(RequestFactory().get('/'), self.actor, self.organization, self.bruno)

    def transfer(self):
        transfer = self.request_transfer()
        with self.captureOnCommitCallbacks(execute=True):
            return transfers.accept_transfer(self.recipient, transfer)

    def attach(self):
        return attachments.create_attachment(self.actor, self.card, SimpleUploadedFile('notes.txt', b'content'))

    def test_everything_changes_account(self):
        attachment = self.attach()
        scrum.set_functions(self.actor, self.board, {'mode': 'scrum'})
        scrum.save_epic(self.actor, self.board, None, 'Launch', 'blue')
        services.update_card(self.actor, Card.objects.get(uuid=self.card.uuid), {'assignees': [self.ana]})
        organization = self.transfer()
        self.assertEqual(organization.tenant, self.bruno.tenant)
        self.assertEqual(organization.name, 'Personal (ana)')
        for model in apps.get_models():
            if issubclass(model, TenantModel):
                for item in model.objects.all():
                    for field in model._meta.concrete_fields:
                        if field.is_relation and issubclass(field.related_model, TenantModel):
                            related = getattr(item, field.name)
                            if related:
                                self.assertEqual(related.tenant, item.tenant, (model, field.name))
        for model in (Board, Card, Attachment):
            self.assertFalse(model.objects.filter(tenant=self.ana.tenant).exists())
        moved = Attachment.objects.get(uuid=attachment.uuid)
        self.assertEqual(moved.file_path.read_bytes(), b'content')
        self.assertTrue(moved.path.startswith(str(self.bruno.tenant.uuid)))
        self.assertFalse(attachment.file_path.exists())
        self.assertFalse(Card.objects.get(uuid=self.card.uuid).assignees.exists())

    def test_who_keeps_access(self):
        carla = self.create_person('carla')
        self.share(self.organization, carla, 'editor')
        self.share(self.board, self.bruno, 'read_only')
        assistant = self.create_assistant(scope=self.board)[0]
        self.transfer()
        board = Board.objects.get(uuid=self.board.uuid)
        access = {user.username: user_can(user, BOARDS_VIEW, board) for user in (
            self.ana, self.bruno, carla, assistant.user)}
        self.assertEqual(list(access.values()), [False, True, True, False])
        self.assertFalse(transfers.get_roles(board.organization).filter(user=self.bruno).exists())

    def test_history(self):
        other = save_organization(self.actor, None, 'Other')
        moved = services.create_board(self.actor, self.organization, 'Moved')
        services.update_board(self.actor, moved, {'organization': other})
        self.transfer()
        entries = ActivityEntry.objects.filter(tenant=self.ana.tenant)
        self.assertEqual(entries.filter(action='transferred').get().organization, None)
        self.assertFalse(entries.filter(board_uuid=self.board.uuid).exists())
        self.assertEqual(entries.filter(board_uuid=moved.uuid).count(), 2)
        self.assertTrue(ActivityEntry.objects.filter(
            tenant=self.bruno.tenant, board_uuid=self.board.uuid, action='created').exists())
        self.client.force_login(self.ana)
        self.assertEqual(self.client.get(reverse('activity_log')).status_code, 200)

    def test_previous_account_keeps_one_organization(self):
        self.transfer()
        self.assertEqual(Organization.objects.get(tenant=self.ana.tenant).name, 'Personal')

    def test_an_error_keeps_the_original_files(self):
        attachment = self.attach()
        transfer = self.request_transfer()
        with patch('tenancy.transfers.change_tenant', side_effect=RuntimeError), self.assertRaises(RuntimeError):
            transfers.accept_transfer(self.recipient, transfer)
        self.assertEqual(Attachment.objects.get().path, attachment.path)
        self.assertEqual([path for path in self.folder.rglob('*') if path.is_file()], [attachment.file_path])

    def test_space_of_the_new_account(self):
        self.attach()
        transfer = self.request_transfer()
        with override_settings(ATTACHMENTS_ACCOUNT_BYTES=3), self.assertRaises(ValidationError):
            transfers.accept_transfer(self.recipient, transfer)
        self.assertEqual(Board.objects.get(uuid=self.board.uuid).tenant, self.ana.tenant)

    def test_expired_or_canceled(self):
        transfer = self.request_transfer()
        with self.assertRaises(ValidationError):
            self.request_transfer()
        OwnershipTransfer.objects.update(sent_at=timezone.now() - timedelta(days=8))
        with self.assertRaises(Http404):
            transfers.accept_transfer(self.recipient, transfer)
        transfer = self.request_transfer()
        transfers.cancel_transfer(self.actor, transfer)
        with self.assertRaises(Http404):
            transfers.accept_transfer(self.recipient, transfer)

    def test_pages(self):
        page = reverse('organization_transfer', args=[self.organization.uuid])
        carla = self.create_person('carla')
        self.client.force_login(self.bruno)
        self.assertEqual(self.client.get(page).status_code, 404)
        self.share(self.organization, carla, 'admin')
        self.assertFalse(user_can(carla, ORGANIZATIONS_TRANSFER, self.organization))
        self.client.force_login(carla)
        self.assertEqual(self.client.post(page, {'username': 'carla'}).status_code, 403)
        self.client.force_login(self.ana)
        self.assertContains(self.client.post(page, {'username': 'ana'}), 'already the owner')
        self.client.post(page, {'username': 'bruno'})
        answer = reverse('transfer_answer', args=[OwnershipTransfer.objects.get().uuid])
        cancel = reverse('transfer_cancel', args=[self.organization.uuid])
        self.client.force_login(carla)
        self.assertEqual(self.client.post(answer, {'answer': 'accept'}).status_code, 404)
        self.assertEqual(self.client.post(cancel).status_code, 404)
        self.client.force_login(self.bruno)
        self.assertEqual(self.client.post(cancel).status_code, 404)
        self.assertContains(self.client.get(reverse('home')), answer)
        self.assertContains(self.client.get(answer), '1 other person')
        self.client.post(answer, {'answer': 'decline'})
        self.assertEqual(Organization.objects.get(uuid=self.organization.uuid).tenant, self.ana.tenant)
        self.request_transfer()
        answer = reverse('transfer_answer', args=[OwnershipTransfer.objects.get().uuid])
        response = self.client.post(answer, {'answer': 'accept'}, follow=True)
        self.assertContains(response, 'You are now the owner')
