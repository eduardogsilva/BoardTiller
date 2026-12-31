import zoneinfo

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils.translation import gettext_lazy as _

from core.colors import COLOR_CHOICES, DEFAULT_COLOR
from core.models import BaseModel


def timezone_choices():
    return [(name, name.replace('_', ' ')) for name in sorted(zoneinfo.available_timezones()) if '/' in name]


def language_choices():
    return settings.LANGUAGES


class User(AbstractUser, BaseModel):
    class Kind(models.TextChoices):
        PERSON = 'person', _('Person')
        ASSISTANT = 'assistant', _('Assistant')

    class Theme(models.TextChoices):
        LIGHT = 'light', _('Light')
        DARK = 'dark', _('Dark')

    first_name = None
    last_name = None
    name = models.CharField(_('name'), max_length=80, blank=True)
    kind = models.CharField(max_length=10, choices=Kind, default=Kind.PERSON, editable=False)
    color = models.CharField(_('color'), max_length=10, choices=COLOR_CHOICES, default=DEFAULT_COLOR)
    # Blank means automatic.
    language = models.CharField(_('language'), max_length=10, choices=language_choices, blank=True)
    theme = models.CharField(_('theme'), max_length=10, choices=Theme, blank=True)
    timezone = models.CharField(_('time zone'), max_length=64, choices=timezone_choices, blank=True)

    def __str__(self):
        return self.name or self.username

    @property
    def is_assistant(self):
        return self.kind == self.Kind.ASSISTANT

    @property
    def initials(self):
        words = str(self).split()
        return ''.join(word[0] for word in words[:2]).upper()

    def get_full_name(self):
        return str(self)

    def get_short_name(self):
        return str(self)
