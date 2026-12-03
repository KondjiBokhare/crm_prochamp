"""Recovery intake: password proof, optional backup code, mailbox proof.

No access/refresh tokens, session, authenticator reset or permission grant is
issued here. Approval and device replacement are intentionally separate.
"""
import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from .email_utils import send_with_google_apps_script
from .mfa_enrollment import new_email_code
from .mfa_recovery import consume_recovery_code
from .models import AccountRecoveryRequest, AccountSecurityLock, TotpDevice, User

logger = logging.getLogger(__name__)


def eligible(user):
    return bool(user.is_active and not user.security_locked_at and user.organization_id and not user.is_superuser
                and not user.is_staff and user.role not in (User.Role.CUSTOMER, User.Role.PLATFORM_ADMIN, User.Role.PLATFORM_SECURITY_OFFICER))


def active_incident(user):
    """Only ordinary locked staff may use restricted recovery, not privileged actors."""
    if (not user.is_active or not user.security_locked_at or not user.organization_id
        or user.is_superuser or user.is_staff or user.security_recovery_approver
        or user.role in (User.Role.ADMIN, User.Role.CUSTOMER, User.Role.PLATFORM_ADMIN, User.Role.PLATFORM_SECURITY_OFFICER)):
        return None
    return AccountSecurityLock.objects.filter(user=user, organization_id=user.organization_id,
        unlocked_at__isnull=True, authenticator_reset_at__isnull=True).order_by('-id').first()


def request_eligible(user, item):
    if item.security_incident_id is None:
        return eligible(user)
    incident = active_incident(user)
    return bool(incident and incident.pk == item.security_incident_id)


def mailbox_digest(user, token_digest, code):
    return salted_hmac('techgear.account.recovery.email', f'{user.pk}:{user.email}:{token_digest}:{code}', algorithm='sha256').hexdigest()


def deliver_recovery_email(user, code):
    subject = 'TechGear account recovery verification'
    message = (f'Your account recovery code is: {code}\n\nIt expires in five minutes. '
               'This request does not grant account access. If you did not request recovery, contact your security administrator immediately.')
    try:
        if settings.EMAIL_PROVIDER == 'apps_script':
            send_with_google_apps_script(user, subject, message)
            return True
        if settings.EMAIL_PROVIDER == 'smtp':
            return send_mail(subject, message, settings.DEFAULT_FROM_EMAIL, [user.email], fail_silently=False) == 1
    except Exception:
        logger.warning('Account recovery email delivery failed user_id=%s', user.pk)
    return False


def begin_recovery(user, device, challenge, code, now, *, assisted=False):
    # Caller holds the account row lock and has validated password challenge.
    from .mfa_service import digest, failed_code, password_digest, reply, unavailable
    if device.confirmed_at is None:
        return failed_code(device, now)
    incident = active_incident(user)
    if not eligible(user) and not incident:
        return reply({'detail': 'Contact your authorized security administrator for recovery.'}, 403)
    requests = AccountRecoveryRequest.objects.filter(user=user)
    requests.filter(status__in=['PENDING_EMAIL', 'PENDING_REVIEW', 'PENDING_APPROVAL', 'APPROVED'], expires_at__lte=now).update(status='EXPIRED', email_digest='', replacement_secret='', replacement_expires_at=None)
    if requests.filter(status__in=['PENDING_REVIEW', 'PENDING_APPROVAL', 'APPROVED'], expires_at__gt=now).exists():
        return reply({'detail': 'A recovery request is already awaiting security review.'}, 409)
    if requests.filter(created_at__gt=now-timedelta(seconds=60)).exists():
        return reply({'detail': 'Wait one minute before requesting another recovery email.'}, 429)
    # Cap even valid assisted requests, independent of login challenge replacement.
    if requests.filter(created_at__gt=now-timedelta(hours=1)).count() >= 5:
        return reply({'detail': 'Recovery request limit reached. Try again later.'}, 429)
    raw = secrets.token_urlsafe(32)
    hashed = digest(raw)
    email_code = new_email_code()
    # A savepoint makes the credential consumption and challenge retirement
    # conditional on delivery. Failed dispatch still counts toward the cooldown.
    with transaction.atomic():
        if not assisted and not consume_recovery_code(device, code, now):
            return failed_code(device, now)
        requests.filter(status='PENDING_EMAIL').update(status='EXPIRED', email_digest='', replacement_secret='', replacement_expires_at=None)
        item = AccountRecoveryRequest.objects.create(user=user, organization_id=user.organization_id, security_incident=incident,
            method='ASSISTED' if assisted else 'BACKUP_CODE', token_digest=hashed,
            email_digest=mailbox_digest(user, hashed, email_code), password_digest=password_digest(user),
            expires_at=now+timedelta(minutes=5))
        challenge.delete()
        delivered = deliver_recovery_email(user, email_code)
        if not delivered:
            transaction.set_rollback(True)
    if not delivered:
        AccountRecoveryRequest.objects.create(user=user, organization_id=user.organization_id, security_incident=incident,
            method='ASSISTED' if assisted else 'BACKUP_CODE', status='EXPIRED', token_digest=hashed,
            email_digest='', password_digest=password_digest(user), expires_at=now)
        return unavailable()
    logger.info('Account recovery email initiated user_id=%s request_id=%s', user.pk, item.pk)
    return reply({'mfa_required': True, 'challenge': raw, 'recovery_email_required': True, 'expires_in': 300}, 202)


@transaction.atomic
def verify_recovery_email(raw, code):
    from .mfa_service import digest, failed_code, limited, password_digest, reply
    invalid = lambda: reply({'detail': 'Invalid or expired recovery challenge. Sign in again.'}, 401)
    if not isinstance(raw, str) or not raw or len(raw) > 128:
        return invalid()
    token_digest = digest(raw)
    user_id = AccountRecoveryRequest.objects.filter(token_digest=token_digest).values_list('user_id', flat=True).first()
    if not user_id:
        return invalid()
    user = User.objects.select_for_update().filter(pk=user_id).first()
    if not user:
        return invalid()
    item = AccountRecoveryRequest.objects.filter(user=user, token_digest=token_digest, status='PENDING_EMAIL').first()
    now = timezone.now()
    if not item or not request_eligible(user, item) or item.expires_at <= now or item.organization_id != user.organization_id or not constant_time_compare(item.password_digest, password_digest(user)):
        return invalid()
    device = TotpDevice.objects.filter(user=user, confirmed_at__isnull=False).first()
    if not device:
        return invalid()
    if limited(device, now):
        return reply({'detail': 'Too many verification attempts. Try again later.'}, 429)
    if not (isinstance(code, str) and len(code) == 6 and code.isascii() and code.isdigit() and constant_time_compare(item.email_digest, mailbox_digest(user, token_digest, code))):
        return failed_code(device, now)
    if item.security_incident_id:
        incident = AccountSecurityLock.objects.select_for_update().get(pk=item.security_incident_id)
        # Mailbox proof (not just an anonymous request) makes replacement mandatory.
        # Invalidate any previously queued unlock, so approval must be requested again.
        incident.requires_authenticator_reset = True
        incident.status = 'LOCKED'
        incident.requested_by = incident.requested_at = None
        incident.request_note = ''
        incident.decided_by = incident.decided_at = None
        incident.decision_note = ''
        incident.revision += 1
        incident.history = [*incident.history, {'action': 'RECOVERY_REQUIRED', 'actor_id': user.pk,
            'at': now.isoformat(), 'note': 'Registered mailbox verified; authenticator replacement required.'}]
        incident.save(update_fields=['requires_authenticator_reset','status','requested_by','requested_at','request_note',
            'decided_by','decided_at','decision_note','revision','history'])
    item.status, item.verified_at, item.email_digest = 'PENDING_REVIEW', now, ''
    item.expires_at = now + timedelta(hours=24)
    item.save(update_fields=['status', 'verified_at', 'email_digest', 'expires_at'])
    logger.info('Account recovery mailbox verified user_id=%s request_id=%s', user.pk, item.pk)
    return reply({'mfa_required': True, 'recovery_request_submitted': True, 'request_id': str(item.pk)}, 202)
