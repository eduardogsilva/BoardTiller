from django.db import models

from core.permissions import ASSISTANTS_MANAGE
from tenancy.access import TenantModel


class IdempotentRequest(TenantModel):
    """A creation request sent with an Idempotency-Key, so repeating it returns the same object."""

    assistant = models.ForeignKey('assistants.Assistant', on_delete=models.CASCADE, related_name='+')
    key = models.CharField(max_length=100)
    fingerprint = models.CharField(max_length=64)
    object_uuid = models.UUIDField(null=True)

    view_permission = ASSISTANTS_MANAGE
    manage_permission = ASSISTANTS_MANAGE
    organization_path = 'assistant__organization'

    class Meta:
        constraints = [models.UniqueConstraint(fields=['assistant', 'key'], name='unique_idempotency_key')]

    def __str__(self):
        return self.key
