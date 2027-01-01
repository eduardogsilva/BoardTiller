from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.timesince import timesince
from django.utils.translation import gettext_lazy as _

from core.permissions import ASSISTANTS_MANAGE
from tenancy.access import TenantModel


class Assistant(TenantModel):
    """The profile of an AI. Its identity, roles and activity belong to the related user."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='assistant')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='created_assistants')
    description = models.CharField(_('description'), max_length=200, blank=True)
    # The last time it reached the request limit of the API.
    limited_at = models.DateTimeField(null=True, editable=False)
    # When its work was last reviewed. The next review starts there.
    reviewed_at = models.DateTimeField(null=True, editable=False)

    view_permission = ASSISTANTS_MANAGE
    manage_permission = ASSISTANTS_MANAGE
    # It belongs to the account and can work in all its organizations.
    organization_path = None

    class Meta:
        verbose_name = _('assistant')
        ordering = ['user__name', 'created']

    def __str__(self):
        return str(self.user)

    @property
    def api_status(self):
        credentials = [*self.api_keys.all(), *(item for item in self.connections.all() if item.access_hash)]
        if not any(credential.is_active for credential in credentials):
            return _('Not connected')
        last_used = max((credential.last_used_at for credential in credentials if credential.last_used_at), default=None)
        if last_used is None:
            return _('Never used')
        if timezone.now() - last_used < timedelta(minutes=1):
            return _('Last used just now')
        return _('Last used %(time)s ago') % {'time': timesince(last_used, depth=1)}


class ApiKey(TenantModel):
    assistant = models.ForeignKey(Assistant, on_delete=models.CASCADE, related_name='api_keys')
    name = models.CharField(_('name'), max_length=100)
    prefix = models.CharField(max_length=12, editable=False)
    key_hash = models.CharField(max_length=64, unique=True, editable=False)
    expires_at = models.DateField(_('expiration date'), null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, editable=False)
    last_used_at = models.DateTimeField(null=True, editable=False)

    view_permission = ASSISTANTS_MANAGE
    manage_permission = ASSISTANTS_MANAGE
    organization_path = None
    activity_secret_fields = ('key_hash',)
    activity_parent_field = 'assistant'

    class Meta:
        verbose_name = _('API key')
        ordering = ['-created']

    def __str__(self):
        return self.name

    @property
    def is_expired(self):
        return self.expires_at is not None and self.expires_at < timezone.localdate()

    @property
    def is_active(self):
        return self.revoked_at is None and not self.is_expired
