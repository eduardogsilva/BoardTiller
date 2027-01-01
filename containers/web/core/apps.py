from django.apps import AppConfig
from django.db.backends.signals import connection_created

from core.database import add_sqlite_functions


class CoreConfig(AppConfig):
    name = 'core'

    def ready(self):
        connection_created.connect(add_sqlite_functions)
