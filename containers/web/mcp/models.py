from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from assistants.models import Assistant
from core.models import BaseModel
from core.permissions import ASSISTANTS_MANAGE
from tenancy.access import TenantModel

# An application that does not renew its access for this long has to be authorized again.
CONNECTION_LIFETIME = timedelta(days=90)


class Client(BaseModel):
    """An AI application that asked to connect. What it says about itself is not verified."""

    # The address of its metadata document, or a random value for the ones registered here.
    client_id = models.CharField(max_length=500, unique=True)
    name = models.CharField(max_length=100)
    redirect_uris = models.JSONField(default=list)
    # Only for metadata documents.
    fetched_at = models.DateTimeField(null=True)

    def __str__(self):
        return self.name


class Connection(TenantModel):
    """The access of an application to this server, as one assistant. Only hashes of the codes and tokens are stored."""

    assistant = models.ForeignKey(Assistant, on_delete=models.CASCADE, related_name='connections')
    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name='connections')
    authorized_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    name = models.CharField(_('name'), max_length=100)
    redirect_uri = models.CharField(max_length=500, editable=False)
    code_challenge = models.CharField(max_length=128, editable=False)
    code_hash = models.CharField(max_length=64, unique=True, editable=False)
    code_expires_at = models.DateTimeField(editable=False)
    # Empty until the application exchanges the code.
    access_hash = models.CharField(max_length=64, blank=True, db_index=True, editable=False)
    access_expires_at = models.DateTimeField(null=True, editable=False)
    refresh_hash = models.CharField(max_length=64, blank=True, db_index=True, editable=False)
    previous_refresh_hash = models.CharField(max_length=64, blank=True, db_index=True, editable=False)
    refreshed_at = models.DateTimeField(null=True, editable=False)
    last_used_at = models.DateTimeField(null=True, editable=False)
    revoked_at = models.DateTimeField(null=True, editable=False)

    view_permission = ASSISTANTS_MANAGE
    manage_permission = ASSISTANTS_MANAGE
    organization_path = None
    activity_secret_fields = ('code_hash', 'access_hash', 'refresh_hash', 'previous_refresh_hash', 'code_challenge')
    activity_parent_field = 'assistant'

    class Meta:
        verbose_name = _('connected application')
        ordering = ['-created']

    def __str__(self):
        return self.name

    @property
    def is_active(self):
        return self.revoked_at is None and self.access_hash != '' and not self.is_expired

    @property
    def is_expired(self):
        return self.refreshed_at is not None and self.refreshed_at < timezone.now() - CONNECTION_LIFETIME
