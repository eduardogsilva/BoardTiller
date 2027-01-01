from django.apps import AppConfig


class ActivityConfig(AppConfig):
    name = 'activity'

    def ready(self):
        from activity import lookups  # noqa: F401
