from django.db import models

from core.models import BaseModel
from core.permissions import ASSISTANTS_MANAGE
from tenancy.access import TenantModel


class IdempotentRequest(TenantModel):
    """A creation request sent with an Idempotency-Key, so repeating it returns the same object."""

    # Who sent the request: one of them.
    assistant = models.ForeignKey('assistants.Assistant', on_delete=models.CASCADE, null=True, related_name='+')
    integration = models.ForeignKey('integrations.Integration', on_delete=models.CASCADE, null=True, related_name='+')
    key = models.CharField(max_length=100)
    fingerprint = models.CharField(max_length=64)
    # More than one when the request creates several objects.
    object_uuids = models.JSONField(default=list)

    view_permission = ASSISTANTS_MANAGE
    manage_permission = ASSISTANTS_MANAGE
    organization_path = None
    # So the requests of an integration follow its board to another account.
    board_path = 'integration__board'

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['assistant', 'key'], name='unique_idempotency_key'),
            models.UniqueConstraint(fields=['integration', 'key'], name='unique_integration_idempotency_key'),
            models.CheckConstraint(
                condition=models.Q(assistant__isnull=True, integration__isnull=False)
                | models.Q(assistant__isnull=False, integration__isnull=True), name='idempotent_request_single_sender'),
        ]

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
