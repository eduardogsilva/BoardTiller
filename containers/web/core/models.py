import uuid

from django.db import models


class BaseModel(models.Model):
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)

    class Meta:
        abstract = True


class UpdateCheck(BaseModel):
    """A single row with the last answer of the update server. See core/updates.py."""

    # Empty when the installed version is up to date, or when the last check failed.
    latest_version = models.CharField(max_length=20, blank=True)
    next_check = models.DateTimeField(null=True)
