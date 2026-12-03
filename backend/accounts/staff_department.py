"""Tenant-admin department transfer, never promotion or implicit access grants."""
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError, APIException

from .approval_authorities import ORDINARY_ROLES
from .incident_investigation import access_snapshot
from .models import StaffAccessChange, TemporaryAdminGrant
from .temporary_admin import revoke_sessions


class DepartmentConflict(APIException):
    status_code = 409
    default_code = 'department_conflict'


def eligible_target(user):
    return bool(user.organization_id and user.role in ORDINARY_ROLES and user.is_active
                and not user.is_staff and not user.is_superuser and not user.security_locked_at
                and not user.security_recovery_approver
                and not TemporaryAdminGrant.objects.filter(delegate=user, status__in=['PENDING_APPROVAL', 'ACTIVE']).exists())


def change_department(request, target, data):
    """Caller holds organization and user locks, and has checked fresh MFA."""
    from crm.models import BusinessApprovalRequest as Approval
    from .views import record_tenant_management_audit

    actor = request.user
    if actor.pk == target.pk or actor.organization_id != target.organization_id or not eligible_target(target):
        raise PermissionDenied('Only active, ordinary staff in your organization can change department.')
    new_role, expected = data['role'], data['expected_role']
    reason = data['role_change_reason']
    if new_role not in ORDINARY_ROLES or new_role == expected:
        raise ValidationError({'role': 'Choose a different ordinary staff department.'})
    if target.role != expected:
        raise DepartmentConflict('Department changed since this record was loaded. Refresh staff records.')
    now = timezone.now()
    old_role = target.role
    before = {**access_snapshot(target), 'role': old_role}
    target.role = new_role
    target.crm_permissions = []
    target.approval_authorities = {}
    # Preserve lowered quota; department transfer is not a rate-limit reset.
    target.save(update_fields=['role', 'crm_permissions', 'approval_authorities'])
    revoke_sessions(target, now)
    # Retire open requests so a later restoration of grants cannot revive old work.
    # No fake reviewer or approver is recorded: this is an administrative invalidation.
    pending = Approval.objects.filter(organization_id=target.organization_id,
        status__in=[Approval.Status.PENDING_REVIEW, Approval.Status.PENDING_APPROVAL]).filter(
        Q(maker_id=target.pk) | Q(reviewer_id=target.pk))
    retired = pending.update(status=Approval.Status.REJECTED, decided_at=now,
        approval_note=f'Invalidated by department transfer of staff #{target.pk}; submit a new request.')
    StaffAccessChange.objects.create(organization_id=target.organization_id, actor_id=actor.pk,
        target_id=target.pk, before=before, after={**access_snapshot(target), 'role': new_role})
    record_tenant_management_audit(request, target.organization, 'UPDATE', 'User', target.pk,
        f'Department {old_role} -> {new_role}; access cleared; sessions revoked; '
        f'{retired} pending approvals invalidated. Reason: {reason}')
