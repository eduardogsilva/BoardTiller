from django.apps import apps
from django.core.exceptions import PermissionDenied
from django.db import models
from django.db.models import Exists, OuterRef, Q
from django.http import Http404
from django.shortcuts import get_object_or_404

from core.models import BaseModel
from core.permissions import ASSISTANT_DENIED_PERMISSIONS, AUTOMATION_PERMISSIONS, roles_granting


class TenantQuerySet(models.QuerySet):
    """The only way to load tenant-owned objects on behalf of a user."""

    def allowing(self, user, permission):
        """Objects in the user's own account, or in an organization or board where a role grants the permission."""
        roles = roles_granting(permission)
        if not user.is_authenticated or not user.is_active:
            return self.none()
        if user.is_assistant and permission in ASSISTANT_DENIED_PERMISSIONS:
            return self.none()
        assignments = apps.get_model('tenancy', 'RoleAssignment').objects.filter(user=user, role__in=roles)
        condition = Q(tenant__owner=user)
        if self.model.organization_path:
            condition |= Exists(assignments.filter(organization=OuterRef(self.model.organization_path)))
        if self.model.board_path:
            condition |= Exists(assignments.filter(board=OuterRef(self.model.board_path)))
        return self.filter(condition)

    def accessible_by(self, user):
        if self.model.view_permission is None:
            raise NotImplementedError(f'{self.model.__name__} must define view_permission')
        return self.allowing(user, self.model.view_permission)

    def editable_by(self, user):
        if self.model.manage_permission is None:
            raise NotImplementedError(f'{self.model.__name__} must define manage_permission')
        return self.allowing(user, self.model.manage_permission)

    def get_accessible_or_404(self, user, **lookup):
        return get_object_or_404(self.accessible_by(user), **lookup)

    def get_editable_or_404(self, user, **lookup):
        """404 for an object the user cannot see, 403 for one the user can see but not change."""
        found = self.get_accessible_or_404(user, **lookup)
        require_permission(user, self.model.manage_permission, found)
        return found


def user_can(user, permission, target):
    """Whether the user has the permission on a tenant-owned object. Every permission check goes through here."""
    return type(target).objects.filter(uuid=target.uuid).allowing(user, permission).exists()


def require_permission(user, permission, target):
    if user_can(user, permission, target):
        return
    if not user_can(user, target.view_permission, target):
        raise Http404
    raise PermissionDenied


def require_actor_permission(actor, permission, target):
    """The same check for the author of a change, which may be an automation."""
    if actor.automation is None:
        require_permission(actor.user, permission, target)
    elif target.scope_board != actor.automation.board or permission not in AUTOMATION_PERMISSIONS:
        raise PermissionDenied


class TenantModel(BaseModel):
    tenant = models.ForeignKey('tenancy.Tenant', on_delete=models.CASCADE, editable=False, related_name='+')

    # Permission codes. Every model sets both.
    view_permission = None
    manage_permission = None
    # Paths to the organization and to the board that contain the object. 'pk' is the object itself, and None is for
    # objects of the whole account, available only to its owner.
    organization_path = 'organization'
    board_path = None
    # Fields whose values are never recorded in the activity log.
    activity_secret_fields = ()
    # Relation to the object whose history includes the changes of this one.
    activity_parent_field = None

    objects = TenantQuerySet.as_manager()

    class Meta:
        abstract = True

    def follow_path(self, path):
        found = self
        if path and path != 'pk':
            for name in path.split('__'):
                found = getattr(found, name) if found is not None else None
        return found if path else None

    @property
    def scope_organization(self):
        return self.follow_path(self.organization_path)

    @property
    def scope_board(self):
        return self.follow_path(self.board_path)

    def save(self, *args, **kwargs):
        for field in self._meta.concrete_fields:
            if field.is_relation and issubclass(field.related_model, TenantModel):
                related = getattr(self, field.name)
                if related is not None and related.tenant_id != self.tenant_id:
                    raise ValueError(f'{field.name} belongs to another tenant.')
        super().save(*args, **kwargs)
