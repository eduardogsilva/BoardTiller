from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from core.models import BaseModel
from core.permissions import MEMBERS_MANAGE, ORGANIZATIONS_MANAGE, ORGANIZATIONS_VIEW, RoleChoices
from tenancy.access import TenantModel


class Tenant(BaseModel):
    """The account of one person. The interface never uses the word tenant."""

    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='tenant')

    def __str__(self):
        return str(self.owner)


class Organization(TenantModel):
    name = models.CharField(_('name'), max_length=100)

    view_permission = ORGANIZATIONS_VIEW
    manage_permission = ORGANIZATIONS_MANAGE
    organization_path = 'pk'

    class Meta:
        verbose_name = _('organization')
        ordering = ['name', 'created']
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'name'], name='unique_organization_name',
                violation_error_message=_('An organization with this name already exists.'),
            ),
        ]

    def __str__(self):
        return self.name


class RoleAssignment(TenantModel):
    """The role of a person or assistant in one organization or in one board."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='role_assignments')
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, null=True, blank=True, related_name='role_assignments')
    board = models.ForeignKey(
        'boards.Board', on_delete=models.CASCADE, null=True, blank=True, related_name='role_assignments')
    role = models.CharField(_('role'), max_length=10, choices=RoleChoices)

    view_permission = MEMBERS_MANAGE
    manage_permission = MEMBERS_MANAGE
    board_path = 'board'

    class Meta:
        verbose_name = _('role')
        ordering = ['created']
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'organization', 'board'], nulls_distinct=False, name='unique_role_assignment'),
            models.CheckConstraint(
                condition=Q(organization__isnull=True, board__isnull=False)
                | Q(organization__isnull=False, board__isnull=True),
                name='role_assignment_single_scope',
            ),
        ]

    def __str__(self):
        return str(self.user)

    @property
    def scope(self):
        return self.board or self.organization

    @property
    def scope_organization(self):
        return self.scope.scope_organization
