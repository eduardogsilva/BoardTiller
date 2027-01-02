import zoneinfo

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.contrib.sessions.models import Session
from django.db import models
from django.db.models.functions import Lower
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
        INTEGRATION = 'integration', _('Integration')

    class Theme(models.TextChoices):
        LIGHT = 'light', _('Light')
        DARK = 'dark', _('Dark')

    first_name = None
    last_name = None
    name = models.CharField(_('name'), max_length=80, blank=True)
    kind = models.CharField(max_length=20, choices=Kind, default=Kind.PERSON, editable=False)
    color = models.CharField(_('color'), max_length=10, choices=COLOR_CHOICES, default=DEFAULT_COLOR)
    # Blank means automatic.
    language = models.CharField(_('language'), max_length=10, choices=language_choices, blank=True)
    theme = models.CharField(_('theme'), max_length=10, choices=Theme, blank=True)
    timezone = models.CharField(_('time zone'), max_length=64, choices=timezone_choices, blank=True)
    email_verified_at = models.DateTimeField(null=True, blank=True, editable=False)
    # A new address, which replaces the current one after it is verified.
    pending_email = models.EmailField(blank=True, editable=False)

    activity_secret_fields = ('password',)

    class Meta(AbstractUser.Meta):
        constraints = [models.UniqueConstraint(
            Lower('email'), condition=models.Q(email_verified_at__isnull=False), name='unique_verified_email')]

    def __str__(self):
        return self.name or self.username

    @property
    def is_assistant(self):
        return self.kind == self.Kind.ASSISTANT

    @property
    def is_integration(self):
        return self.kind == self.Kind.INTEGRATION

    @property
    def is_person(self):
        return self.kind == self.Kind.PERSON

    @property
    def initials(self):
        words = str(self).split()
        return ''.join(word[0] for word in words[:2]).upper()

    def get_full_name(self):
        return str(self)

    def get_short_name(self):
        return str(self)


class EmailRequest(BaseModel):
    """A message requested by someone, kept for one day to limit how many are sent. The address is not readable."""

    address_hash = models.CharField(max_length=64)
    ip_address = models.GenericIPAddressField(null=True)

    class Meta:
        indexes = [models.Index(fields=['address_hash', 'created']), models.Index(fields=['ip_address', 'created'])]


class UsedChallenge(BaseModel):
    """A solution accepted by a form, kept until it expires because each one is accepted only once."""

    challenge = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField(db_index=True)


class SignInAttempt(BaseModel):
    """A form sent without signing in, kept for one hour to limit how many each address sends."""

    network = models.GenericIPAddressField()
    succeeded = models.BooleanField(default=False)

    class Meta:
        indexes = [models.Index(fields=['network', 'created'])]


class SignInCode(BaseModel):
    """A code sent by email to complete a sign-in, kept for one hour to limit how many are sent."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='sign_in_codes')
    code_hash = models.CharField(max_length=64)
    failures = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['-created']


class UserSession(BaseModel):
    """What the account page displays about a session. It is deleted with the session."""

    session = models.OneToOneField(Session, on_delete=models.CASCADE, related_name='user_session')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='sessions')
    ip_address = models.GenericIPAddressField(null=True)
    browser = models.CharField(max_length=100, blank=True)
    signed_in_at = models.DateTimeField()
    last_activity = models.DateTimeField()

    class Meta:
        ordering = ['-last_activity']
