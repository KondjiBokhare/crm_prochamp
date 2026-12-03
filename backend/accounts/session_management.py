"""Tenant-scoped ordinary staff session inventory and revocation."""
import uuid
import unicodedata

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .action_mfa import require_action_mfa
from .approval_authorities import ORDINARY_ROLES
from .models import AuthSession, MfaLoginChallenge, Organization, RefreshToken, User
from .permissions import IsOrganizationAdminWithCRMPagePermission


def targets(actor):
    return User.objects.filter(organization_id=actor.organization_id, role__in=ORDINARY_ROLES,
                               is_staff=False, is_superuser=False, security_recovery_approver=False).exclude(pk=actor.pk)


def active_sessions(target):
    return AuthSession.objects.filter(user=target, revoked_at__isnull=True, expires_at__gt=timezone.now())


def no_store(data):
    response = Response(data)
    response['Cache-Control'] = 'no-store'
    return response


class StaffSessionView(APIView):
    permission_classes = [IsAuthenticated, IsOrganizationAdminWithCRMPagePermission]
    crm_page_permission = 'userManagement'

    def get(self, request, pk):
        target = targets(request.user).filter(pk=pk).first()
        if target is None:
            raise NotFound('Staff account not found.')
        rows = list(active_sessions(target).order_by('-created_at', 'pk')[:101])
        return no_store({'results': [{'id': str(row.pk), 'created_at': row.created_at.isoformat(),
                                     'expires_at': row.expires_at.isoformat(),
                                     'mfa_verified': row.mfa_verified_at is not None} for row in rows[:100]],
                         'truncated': len(rows) > 100})

    def post(self, request, pk):
        if not isinstance(request.data, dict) or set(request.data) != {'session_id', 'reason'}:
            raise ValidationError('Provide session_id (or null for all) and reason only.')
        reason = request.data['reason']
        if not isinstance(reason, str) or not 10 <= len(reason.strip()) <= 300 or any(unicodedata.category(c).startswith('C') for c in reason):
            raise ValidationError('Provide a plain-text reason of 10–300 characters.')
        sid = request.data['session_id']
        if sid is not None:
            try:
                if not isinstance(sid, str) or str(uuid.UUID(sid)) != sid:
                    raise ValueError
            except (ValueError, AttributeError):
                raise ValidationError('Invalid session identifier.')
        if not targets(request.user).filter(pk=pk).exists():
            raise NotFound('Staff account not found.')
        denied = require_action_mfa(request, 'staff_session_revoke', force=True)
        if denied is not None:
            return denied
        with transaction.atomic():
            Organization.objects.select_for_update().get(pk=request.user.organization_id)
            actor = User.objects.select_for_update().get(pk=request.user.pk)
            auth = request.auth if isinstance(request.auth, dict) else {}
            if (actor.role != User.Role.ADMIN or actor.is_superuser or not actor.is_active or actor.security_locked_at
                    or actor.organization_id != request.user.organization_id or 'userManagement' not in (actor.crm_permissions or [])
                    or not auth.get('sid') or not active_sessions(actor).filter(pk=auth['sid'], mfa_verified_at__isnull=False).exists()):
                raise PermissionDenied('Administrative authority changed. Sign in again.')
            target = targets(actor).select_for_update().filter(pk=pk).first()
            if target is None:
                raise NotFound('Staff account not found.')
            sessions = AuthSession.objects.filter(user=target, revoked_at__isnull=True)
            if sid is not None:
                sessions = sessions.filter(pk=sid, expires_at__gt=timezone.now())
                if not sessions.exists():
                    raise NotFound('Active session not found.')
            now = timezone.now()
            tokens = RefreshToken.objects.filter(user=target, revoked_at__isnull=True)
            if sid is not None:
                tokens = tokens.filter(session_id=sid)
            count = sessions.update(revoked_at=now)
            tokens.update(revoked_at=now)
            if sid is None:
                MfaLoginChallenge.objects.filter(user=target).delete()
            from crm.models import AuditLog
            AuditLog.objects.create(organization_id=actor.organization_id, user=actor,
                                    action=AuditLog.ActionType.UPDATE, entity_type='User', entity_id=str(target.pk),
                                    description=f'Staff session revocation: {count} session(s); scope={"all" if sid is None else "single"}; reason={reason.strip()}')
        return no_store({'revoked': count})
