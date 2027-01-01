import io
import shutil
import tempfile
from base64 import b64encode
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from PIL import Image

from boards import attachments, services
from boards.models import Attachment
from core.actor import Actor
from core.testing import BoardTestCase


class AttachmentTests(BoardTestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        self.enterContext(override_settings(ATTACHMENTS_ROOT=self.folder))
        self.client.force_login(self.ana)

    def upload(self, content=b'content', name='notes.txt'):
        return self.client.post(
            reverse('attachment_create', args=[self.card.uuid]), {'file': SimpleUploadedFile(name, content)})

    def create(self, **values):
        self.assertEqual(self.upload(**values).status_code, 201)
        return Attachment.objects.latest('created')

    def get_files(self):
        return [path for path in self.folder.rglob('*') if path.is_file()]

    def get_image(self):
        content = io.BytesIO()
        Image.new('RGB', (1200, 600), 'blue').save(content, 'JPEG')
        return content.getvalue()

    def test_upload_and_download(self):
        attachment = self.create()
        self.assertTrue(attachment.path.startswith(f'{self.ana.tenant.uuid}/'))
        response = self.client.get(reverse('attachment_download', args=[attachment.uuid]))
        self.assertEqual(b''.join(response.streaming_content), b'content')
        self.assertIn('attachment', response['Content-Disposition'])

    def test_image_has_a_thumbnail(self):
        attachment = self.create(content=self.get_image(), name='photo.jpg')
        self.assertTrue(attachment.has_thumbnail)
        response = self.client.get(reverse('attachment_thumbnail', args=[attachment.uuid]))
        self.assertEqual(response['Content-Type'], 'image/webp')
        self.assertEqual(Image.open(io.BytesIO(b''.join(response.streaming_content))).size, (480, 240))

    def test_html_disguised_as_image_is_downloaded(self):
        attachment = self.create(content=b'<script>alert(1)</script>', name='photo.png')
        response = self.client.get(reverse('attachment_download', args=[attachment.uuid]))
        self.assertIn('attachment', response['Content-Disposition'])
        self.assertIn('sandbox', response['Content-Security-Policy'])
        b''.join(response.streaming_content)

    def test_name_cannot_leave_the_folder(self):
        self.assertEqual(attachments.clean_name('../../etc/pass\nwd'), 'passwd')
        self.assertEqual(attachments.clean_name('C:\\files\\a.txt'), 'a.txt')
        self.assertTrue(attachments.clean_name('a' * 300 + '.pdf').endswith('.pdf'))

    def test_limits(self):
        with override_settings(ATTACHMENT_MAX_BYTES=5):
            self.assertEqual(self.upload().status_code, 422)
        with override_settings(ATTACHMENTS_ACCOUNT_BYTES=10):
            self.assertEqual(self.upload().status_code, 201)
            self.assertEqual(self.upload().status_code, 422)
        self.assertEqual(self.upload(content=b'').status_code, 422)
        self.assertEqual(len(self.get_files()), 1)

    def test_other_account_cannot_reach_the_files(self):
        attachment = self.create(content=self.get_image(), name='photo.jpg')
        self.client.force_login(self.bruno)
        for name in ('attachment_download', 'attachment_thumbnail', 'attachment_delete'):
            self.assertEqual(self.client.get(reverse(name, args=[attachment.uuid])).status_code, 404)
        self.assertEqual(self.upload().status_code, 404)

    def test_viewer_downloads_but_does_not_change(self):
        attachment = self.create()
        self.share(self.board, self.bruno, 'read_only')
        self.client.force_login(self.bruno)
        response = self.client.get(reverse('attachment_download', args=[attachment.uuid]))
        self.assertEqual(response.status_code, 200)
        b''.join(response.streaming_content)
        self.assertEqual(self.upload().status_code, 403)
        self.assertEqual(self.client.post(reverse('attachment_delete', args=[attachment.uuid])).status_code, 403)

    def test_deletion_removes_the_files(self):
        attachment = self.create(content=self.get_image(), name='photo.jpg')
        self.assertEqual(len(self.get_files()), 2)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse('attachment_delete', args=[attachment.uuid]))
        self.assertEqual(self.get_files(), [])

    def test_deleting_the_board_removes_the_files(self):
        self.create()
        with self.captureOnCommitCallbacks(execute=True):
            services.delete_board(Actor(self.ana), self.board)
        self.assertEqual(self.get_files(), [])

    def test_api(self):
        assistant, key = self.create_assistant(scope=self.board)
        headers = {'Authorization': f'Bearer {key}', 'Idempotency-Key': 'one'}
        url = f'/api/v1/cards/{self.card.uuid}/attachments'
        for _attempt in range(2):
            response = self.client.post(url, {'file': SimpleUploadedFile('a.csv', b'a,b')}, headers=headers)
            self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(Attachment.objects.count(), 1)
        headers['Idempotency-Key'] = 'two'
        response = self.client.post(
            f'{url}/base64', {'name': 'b.md', 'content_base64': b64encode(b'# Title').decode()},
            content_type='application/json', headers=headers)
        uuid = response.json()['uuid']
        self.assertEqual(
            self.client.get(f'/api/v1/attachments/{uuid}/text', headers=headers).json()['text'], '# Title')
        response = self.client.get(f'/api/v1/attachments/{uuid}/content', headers=headers)
        self.assertEqual(b''.join(response.streaming_content), b'# Title')
        card = self.client.get(f'/api/v1/cards/{self.card.uuid}', headers=headers).json()
        self.assertEqual([item['name'] for item in card['attachments']], ['a.csv', 'b.md'])

    def test_api_refuses_binary_as_text_and_other_accounts(self):
        attachment = self.create(content=self.get_image(), name='photo.jpg')
        assistant, key = self.create_assistant()
        url = f'/api/v1/attachments/{attachment.uuid}/text'
        headers = {'Authorization': f'Bearer {key}'}
        self.assertEqual(self.client.get(url, headers=headers).status_code, 404)
        self.share(self.board, assistant.user, 'read_only')
        self.assertEqual(self.client.get(url, headers=headers).status_code, 422)
