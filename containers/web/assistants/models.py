from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from core.permissions import ASSISTANTS_MANAGE
from tenancy.access import TenantModel


class Assistant(TenantModel):
    """The profile of an AI. Its identity, roles and activity belong to the related user."""

    organization = models.ForeignKey('tenancy.Organization', on_delete=models.CASCADE, related_name='assistants')
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='assistant')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='created_assistants')
    description = models.CharField(_('description'), max_length=200, blank=True)
    # The last time it reached the request limit of the API.
    limited_at = models.DateTimeField(null=True, editable=False)

    view_permission = ASSISTANTS_MANAGE
    manage_permission = ASSISTANTS_MANAGE

    class Meta:
        verbose_name = _('assistant')
        ordering = ['user__name', 'created']

    def __str__(self):
        return str(self.user)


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
    organization_path = 'assistant__organization'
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
