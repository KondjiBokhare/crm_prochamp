"""Independent tenant staff recovery authorization. No reset credential issued."""
import logging
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView
from rest_framework.exceptions import PermissionDenied, NotFound, ValidationError
from django.db.models import Q
from .account_recovery import eligible, request_eligible
from .action_mfa import require_action_mfa
from .mfa_service import password_digest, reply
from .models import AccountRecoveryRequest as Recovery, AuthSession, TotpDevice, User

logger = logging.getLogger(__name__)


def recovery_authority(user):
    if not eligible(user):
        return ''
    if user.role == User.Role.ADMIN and 'userManagement' in (user.crm_permissions or []):
        return 'REVIEWER'
    if user.role == User.Role.MANAGEMENT and user.security_recovery_approver:
        return 'APPROVER'
    return ''


def verified_session(request, actor):
    payload = request.auth if isinstance(request.auth, dict) else {}
    return bool(payload.get('sid') and AuthSession.objects.filter(pk=payload['sid'], user=actor,
        revoked_at__isnull=True, expires_at__gt=timezone.now(), mfa_verified_at__isnull=False).exists()
        and TotpDevice.objects.filter(user=actor, confirmed_at__isnull=False).exists())


def scoped(actor, authority):
    rows = Recovery.objects.filter(organization_id=actor.organization_id, user__organization_id=actor.organization_id,
        user__is_active=True, user__is_superuser=False, user__is_staff=False, verified_at__isnull=False
    ).exclude(user__role__in=[User.Role.ADMIN, User.Role.CUSTOMER, User.Role.PLATFORM_ADMIN, User.Role.PLATFORM_SECURITY_OFFICER]).exclude(user=actor)
    if authority == 'REVIEWER':
        return rows.filter(Q(status='PENDING_REVIEW', expires_at__gt=timezone.now()) | Q(reviewed_by=actor))
    return rows.exclude(reviewed_by=actor).filter(reviewed_at__isnull=False, reviewed_by__isnull=False).filter(
        Q(status='PENDING_APPROVAL', expires_at__gt=timezone.now()) | Q(decided_by=actor))


def display(item):
    return {'id': str(item.pk), 'email': item.user.email, 'role': item.user.role, 'method': item.method,
        'status': 'EXPIRED' if item.expires_at <= timezone.now() and item.status in ('PENDING_REVIEW','PENDING_APPROVAL','APPROVED') else item.status,
        'verified_at': item.verified_at, 'expires_at': item.expires_at, 'reviewed_by': item.reviewed_by_id,
        'reviewed_at': item.reviewed_at, 'review_note': item.review_note, 'decided_by': item.decided_by_id,
        'security_incident_id': item.security_incident_id, 'completed_at': item.completed_at, 'decided_at': item.decided_at, 'decision_note': item.decision_note}


class RecoveryQueueView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        actor = request.user
        authority = recovery_authority(actor)
        if not authority or not verified_session(request, actor):
            raise PermissionDenied('Verified recovery authority required.')
        rows = scoped(actor, authority).select_related('user').order_by('-created_at')[:100]
        return reply({'authority': authority, 'requests': [display(row) for row in rows]})


class RecoveryDecisionView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        actor = request.user
        authority = recovery_authority(actor)
        if not authority or not verified_session(request, actor):
            raise PermissionDenied('Verified recovery authority required.')
        action, note = request.data.get('decision'), request.data.get('note')
        allowed = ('VERIFY', 'REJECT') if authority == 'REVIEWER' else ('APPROVE', 'REJECT')
        if action not in allowed or not isinstance(note, str) or not 1 <= len(note.strip()) <= 500:
            raise ValidationError('A valid decision and a nonempty note (maximum 500 characters) are required.')
        candidate = scoped(actor, authority).filter(pk=pk).first()
        if not candidate:
            raise NotFound()
        expected = 'PENDING_REVIEW' if authority == 'REVIEWER' else 'PENDING_APPROVAL'
        if candidate.status != expected:
            return reply({'detail': 'This request is no longer awaiting your decision.'}, 409)
        denied = require_action_mfa(request, 'recovery_decision', force=True)
        if denied is not None:
            return denied
        # Same account-before-request lock order as recovery intake. Lock the actor,
        # target and recorded reviewer in stable order, then recheck all authority.
        with transaction.atomic():
            ids = {actor.pk, candidate.user_id}
            if candidate.reviewed_by_id:
                ids.add(candidate.reviewed_by_id)
            users = {u.pk: u for u in User.objects.select_for_update().filter(pk__in=ids).order_by('pk')}
            actor = users.get(actor.pk)
            target = users.get(candidate.user_id)
            if not actor or recovery_authority(actor) != authority or not verified_session(request, actor):
                raise PermissionDenied('Recovery authority changed.')
            item = scoped(actor, authority).select_for_update().filter(pk=pk).first()
            if not item or not target:
                raise NotFound()
            now = timezone.now()
            if item.status != expected or item.expires_at <= now:
                return reply({'detail': 'This request is no longer awaiting your decision.'}, 409)
            if (not request_eligible(target, item) or target.pk == actor.pk or target.organization_id != actor.organization_id
                or not constant_time_compare(item.password_digest, password_digest(target))):
                return reply({'detail': 'Account details changed. Submit a new recovery request.'}, 409)
            if authority == 'REVIEWER':
                item.reviewed_by, item.reviewed_at, item.review_note = actor, now, note.strip()
                item.status = 'PENDING_APPROVAL' if action == 'VERIFY' else 'REJECTED'
                item.save(update_fields=['reviewed_by','reviewed_at','review_note','status'])
            else:
                reviewer = users.get(item.reviewed_by_id)
                if (not reviewer or reviewer.pk in (actor.pk, target.pk) or reviewer.organization_id != actor.organization_id
                    or recovery_authority(reviewer) != 'REVIEWER'):
                    return reply({'detail': 'Independent reviewer authorization is no longer valid.'}, 409)
                item.decided_by, item.decided_at, item.decision_note = actor, now, note.strip()
                item.status = 'APPROVED' if action == 'APPROVE' else 'REJECTED'
                item.save(update_fields=['decided_by','decided_at','decision_note','status'])
            logger.info('Recovery decision recorded request_id=%s actor_id=%s status=%s', item.pk, actor.pk, item.status)
            return reply(display(item))
