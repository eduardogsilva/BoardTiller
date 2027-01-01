from django.db import models

from core.models import BaseModel
from core.permissions import ASSISTANTS_MANAGE
from tenancy.access import TenantModel


class IdempotentRequest(TenantModel):
    """A creation request sent with an Idempotency-Key, so repeating it returns the same object."""

    assistant = models.ForeignKey('assistants.Assistant', on_delete=models.CASCADE, related_name='+')
    key = models.CharField(max_length=100)
    fingerprint = models.CharField(max_length=64)
    # More than one when the request creates several objects.
    object_uuids = models.JSONField(default=list)

    view_permission = ASSISTANTS_MANAGE
    manage_permission = ASSISTANTS_MANAGE
    organization_path = None

    class Meta:
        constraints = [models.UniqueConstraint(fields=['assistant', 'key'], name='unique_idempotency_key')]

    def __str__(self):
        return self.key


class ApiUsage(BaseModel):
    """Requests of an assistant, or invalid keys from an address, in one minute. Kept for one hour."""

    source = models.CharField(max_length=60)
    minute = models.DateTimeField()
    requests = models.PositiveIntegerField(default=0)
    changes = models.PositiveIntegerField(default=0)
    was_refused = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['source', 'minute'], name='unique_api_usage')]
