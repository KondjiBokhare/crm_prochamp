"""Emergency staff lock, independent unlock, and durable decision history."""
import logging
from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView
from .action_mfa import require_action_mfa
from .email_utils import send_with_google_apps_script
from .mfa_service import reply
from .models import (AccountSecurityLock, AccountRecoveryRequest, AuthSession, MfaLoginChallenge, RefreshToken, User)
from .recovery_authorization import recovery_authority, verified_session

logger = logging.getLogger(__name__)


def targets(actor):
    # Tenant administrators cannot disable independent security approvers or privileged accounts.
    return User.objects.filter(organization_id=actor.organization_id, is_active=True,
        is_superuser=False, is_staff=False, security_recovery_approver=False).exclude(
        role__in=[User.Role.ADMIN, User.Role.CUSTOMER, User.Role.PLATFORM_ADMIN, User.Role.PLATFORM_SECURITY_OFFICER]).exclude(pk=actor.pk)


def notify(item_id, unlocked=False):
    # Notification cannot roll back an already committed containment decision.
    try:
        item = AccountSecurityLock.objects.select_related('user').get(pk=item_id)
        subject = 'TechGear account security alert'
        message = ('An authorized security officer approved removal of your account security lock.' if unlocked else
            'Your account has been temporarily locked by an authorized administrator and prior sessions revoked.')
        message += '\nContact your organization security administrator using a trusted channel if unexpected.'
        if settings.EMAIL_PROVIDER == 'apps_script':
            send_with_google_apps_script(item.user, subject, message)
            sent = True
        elif settings.EMAIL_PROVIDER == 'smtp':
            sent = send_mail(subject, message, settings.DEFAULT_FROM_EMAIL, [item.user.email], fail_silently=False) == 1
        else:
            sent = False
        AccountSecurityLock.objects.filter(pk=item_id).update(**{'unlock_alert_sent' if unlocked else 'alert_sent': sent})
        if not sent:
            logger.warning('Security alert not delivered incident_id=%s', item_id)
    except Exception:
        logger.warning('Security alert delivery failed incident_id=%s', item_id)


def display(item):
    return {key: getattr(item, key) for key in ('id','user_id','status','locked_at','lock_reason','locked_by_id',
        'requested_at','requested_by_id','request_note','decided_at','decided_by_id','decision_note','unlocked_at','alert_sent','unlock_alert_sent','revision','history','requires_authenticator_reset','authenticator_reset_at') } | {'email': item.user.email}


class SecurityLockQueueView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        actor = request.user
        authority = recovery_authority(actor)
        if not authority or not verified_session(request, actor):
            raise PermissionDenied('Verified security authority required.')
        rows = AccountSecurityLock.objects.filter(organization_id=actor.organization_id, user__organization_id=actor.organization_id)
        if authority == 'APPROVER':
            rows = rows.filter(requested_at__isnull=False)
        people = list(targets(actor).order_by('email').values('id','email','role','security_locked_at')[:500]) if authority == 'REVIEWER' else []
        return reply({'authority': authority, 'staff': people, 'incidents': [display(x) for x in rows.select_related('user').order_by('-id')[:100]]})


class SecurityLockDecisionView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        actor = request.user
        authority = recovery_authority(actor)
        if not authority or not verified_session(request, actor):
            raise PermissionDenied('Verified security authority required.')
        action, note = request.data.get('decision'), request.data.get('note')
        allowed = ('LOCK','LOCK_FOR_RECOVERY','REQUEST_UNLOCK') if authority == 'REVIEWER' else ('APPROVE_UNLOCK','REJECT_UNLOCK')
        if action not in allowed or not isinstance(note, str) or not 1 <= len(note.strip()) <= 500:
            raise ValidationError('A valid decision and a reason (1–500 characters) are required.')
        candidate = targets(actor).filter(pk=pk).first()
        if not candidate:
            raise NotFound()
        incident = AccountSecurityLock.objects.filter(user=candidate, organization_id=actor.organization_id, unlocked_at__isnull=True).order_by('-id').first()
        if action not in ('LOCK','LOCK_FOR_RECOVERY') and not incident:
            raise NotFound()
        if authority == 'APPROVER' and (incident.status != 'PENDING_UNLOCK' or incident.requested_by_id in (None, actor.pk, pk)):
            raise NotFound()
        if action not in ('LOCK','LOCK_FOR_RECOVERY') and (request.data.get('incident_id') != incident.pk or request.data.get('revision') != incident.revision):
            return reply({'detail':'Security incident changed. Refresh the queue.'},409)
        denied = require_action_mfa(request, 'security_lock_decision', force=True)
        if denied is not None:
            return denied
        with transaction.atomic():
            ids = {actor.pk, pk}
            if incident and incident.requested_by_id:
                ids.add(incident.requested_by_id)
            users = {u.pk: u for u in User.objects.select_for_update().filter(pk__in=ids).order_by('pk')}
            actor, target = users.get(actor.pk), users.get(pk)
            if not actor or recovery_authority(actor) != authority or not verified_session(request, actor):
                raise PermissionDenied('Security authority changed.')
            if not target or not targets(actor).filter(pk=pk).exists():
                raise NotFound()
            now = timezone.now()
            active = AccountSecurityLock.objects.select_for_update().filter(user=target, organization_id=actor.organization_id, unlocked_at__isnull=True).order_by('-id').first()
            if action in ('LOCK','LOCK_FOR_RECOVERY'):
                if target.security_locked_at or active:
                    return reply({'detail':'Account already locked.'},409)
                target.security_locked_at = now
                target.save(update_fields=['security_locked_at'])
                AuthSession.objects.filter(user=target, revoked_at__isnull=True).update(revoked_at=now)
                RefreshToken.objects.filter(user=target, revoked_at__isnull=True).update(revoked_at=now)
                MfaLoginChallenge.objects.filter(user=target).delete()
                AccountRecoveryRequest.objects.filter(user=target, status__in=['PENDING_EMAIL','PENDING_REVIEW','PENDING_APPROVAL','APPROVED']).update(status='EXPIRED', email_digest='', replacement_secret='', replacement_expires_at=None)
                active = AccountSecurityLock.objects.create(user=target, organization_id=actor.organization_id, locked_by=actor, lock_reason=note.strip(), requires_authenticator_reset=action == 'LOCK_FOR_RECOVERY')
                transaction.on_commit(lambda item_id=active.pk: notify(item_id))
            elif not active or not target.security_locked_at or active.pk != incident.pk or active.revision != incident.revision:
                return reply({'detail':'Security incident changed.'},409)
            elif action == 'REQUEST_UNLOCK':
                if active.requires_authenticator_reset and not active.authenticator_reset_at:
                    return reply({'detail':'Authenticator replacement required before unlock.'},409)
                if active.status not in ('LOCKED','UNLOCK_REJECTED'):
                    return reply({'detail':'Unlock already awaiting approval.'},409)
                active.status, active.requested_by, active.requested_at, active.request_note = 'PENDING_UNLOCK', actor, now, note.strip()
                active.decided_by, active.decided_at, active.decision_note = None, None, ''
                active.save(update_fields=['status','requested_by','requested_at','request_note','decided_by','decided_at','decision_note'])
            else:
                reviewer = users.get(active.requested_by_id)
                if (active.status != 'PENDING_UNLOCK' or not reviewer or reviewer.pk in (actor.pk,target.pk)
                    or reviewer.organization_id != actor.organization_id or recovery_authority(reviewer) != 'REVIEWER'):
                    return reply({'detail':'Independent unlock request is no longer valid.'},409)
                active.decided_by, active.decided_at, active.decision_note = actor, now, note.strip()
                # Rejection closes the unlock attempt but preserves the lock. A new request
                # must be submitted by an admin; rejected evidence remains in the event log.
                if action == 'APPROVE_UNLOCK':
                    if active.requires_authenticator_reset and not active.authenticator_reset_at:
                        return reply({'detail':'Authenticator replacement required before unlock.'},409)
                    # Retire every restricted password and recovery challenge on unlock.
                    MfaLoginChallenge.objects.filter(user=target).delete()
                    AccountRecoveryRequest.objects.filter(user=target, security_incident=active, status__in=['PENDING_EMAIL','PENDING_REVIEW','PENDING_APPROVAL','APPROVED']).update(status='EXPIRED', email_digest='', replacement_secret='', replacement_expires_at=None)
                    active.status, active.unlocked_at = 'UNLOCKED', now
                    target.security_locked_at = None
                    target.save(update_fields=['security_locked_at'])
                    transaction.on_commit(lambda item_id=active.pk: notify(item_id, unlocked=True))
                else:
                    active.status = 'UNLOCK_REJECTED'
                active.save(update_fields=['status','unlocked_at','decided_by','decided_at','decision_note'])
            active.history = [*active.history, {'action': action, 'actor_id': actor.pk, 'at': now.isoformat(), 'note': note.strip()}]
            if action not in ('LOCK','LOCK_FOR_RECOVERY'):
                active.revision += 1
            active.save(update_fields=['history','revision'])
            logger.warning('Account security decision incident_id=%s actor_id=%s target_id=%s action=%s',active.pk, actor.pk, target.pk, action)
            return reply(display(active))
