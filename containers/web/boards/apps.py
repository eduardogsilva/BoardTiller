from django.apps import AppConfig
from django.db.models.signals import post_delete


class BoardsConfig(AppConfig):
    name = 'boards'

    def ready(self):
        from boards.attachments import remove_files_of
        post_delete.connect(remove_files_of, sender=self.get_model('Attachment'))
