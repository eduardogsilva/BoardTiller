from django.apps import AppConfig
from django.db.models.signals import post_delete


class IntegrationsConfig(AppConfig):
    name = 'integrations'

    def ready(self):
        from integrations.services import delete_user_of
        post_delete.connect(delete_user_of, sender=self.get_model('Integration'))
