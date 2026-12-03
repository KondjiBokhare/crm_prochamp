"""Approved recovery completion. Never issues a normal session."""
import logging
import secrets
from datetime import timedelta
from types import SimpleNamespace

import pyotp
from django.contrib.auth.hashers import check_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from cryptography.fernet import InvalidToken
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.debug import sensitive_variables

from .account_recovery import eligible, active_incident, request_eligible, mailbox_digest, deliver_recovery_email
from .mfa_enrollment import new_email_code
from .mfa_service import cipher, digest, enrollment_payload, failed_code, limited, password_digest, reply, unavailable
from .models import AccountRecoveryRequest as Recovery, AccountSecurityLock, AuthSession, MfaLoginChallenge, RefreshToken, TotpDevice, User
from .recovery_authorization import recovery_authority

logger = logging.getLogger(__name__)


def invalid():
    return reply({'detail': 'Invalid or expired approved recovery. Sign in again or contact your security administrator.'}, 401)


def approved_recovery_available(user, now):
    incident = active_incident(user)
    if user.role == User.Role.ADMIN or not (eligible(user) or incident):
        return False
    return Recovery.objects.filter(user=user, organization_id=user.organization_id,
        security_incident=incident, status='APPROVED', expires_at__gt=now,
        password_digest=password_digest(user)).exists()


def lock_approved(candidate):
    """Acquire account rows in stable order before the recovery row; recheck authority."""
    if not candidate or not candidate.reviewed_by_id or not candidate.decided_by_id:
        return None, None, None
    ids = {candidate.user_id, candidate.reviewed_by_id, candidate.decided_by_id}
    if len(ids) != 3:
        return None, None, None
    users = {u.pk: u for u in User.objects.select_for_update().filter(pk__in=ids).order_by('pk')}
    user = users.get(candidate.user_id)
    reviewer = users.get(candidate.reviewed_by_id)
    approver = users.get(candidate.decided_by_id)
    item = Recovery.objects.select_for_update().filter(pk=candidate.pk, status='APPROVED').first()
    now = timezone.now()
    if (not item or not user or not reviewer or not approver or not request_eligible(user, item) or user.role == User.Role.ADMIN
        or item.user_id != user.pk or item.reviewed_by_id != reviewer.pk or item.decided_by_id != approver.pk
        or not item.verified_at or not item.reviewed_at or not item.decided_at or item.expires_at <= now
        or item.organization_id != user.organization_id or reviewer.organization_id != user.organization_id
        or approver.organization_id != user.organization_id or recovery_authority(reviewer) != 'REVIEWER'
        or recovery_authority(approver) != 'APPROVER' or not constant_time_compare(item.password_digest, password_digest(user))):
        return None, None, None
    device = TotpDevice.objects.filter(user=user, confirmed_at__isnull=False).first()
    return item, user, device


def raw_valid(raw):
    return isinstance(raw, str) and 0 < len(raw) <= 128


def code_valid(code):
    return isinstance(code, str) and len(code) == 6 and code.isascii() and code.isdigit()


@transaction.atomic
def begin_replacement(raw):
    if not raw_valid(raw):
        return invalid()
    login_digest = digest(raw)
    candidate = Recovery.objects.filter(user__mfa_login_challenge__token_digest=login_digest,
        status='APPROVED', expires_at__gt=timezone.now()).order_by('-created_at').first()
    item, user, device = lock_approved(candidate)
    if not item or not device:
        return invalid()
    now = timezone.now()
    challenge = MfaLoginChallenge.objects.filter(user=user, token_digest=login_digest,
        expires_at__gt=now, enrollment_email_digest='').first()
    if not challenge or not constant_time_compare(challenge.password_digest, password_digest(user)):
        return invalid()
    if limited(device, now):
        return reply({'detail': 'Too many verification attempts. Try again later.'}, 429)
    if item.replacement_sent_at and now < item.replacement_sent_at + timedelta(seconds=60):
        return reply({'detail': 'Wait one minute before requesting a new recovery email.'}, 429)
    # Count every dispatch attempt, even when delivery fails. The approved request
    # can be restarted with fresh password proof, but never extended past approval expiry.
    item.replacement_sent_at = now
    item.replacement_secret = ''
    item.replacement_expires_at = None
    item.email_digest = ''
    item.token_digest = digest(secrets.token_urlsafe(32))
    item.save(update_fields=['replacement_sent_at','replacement_secret','replacement_expires_at','email_digest','token_digest'])
    new_raw = secrets.token_urlsafe(32)
    code = new_email_code()
    if not deliver_recovery_email(user, code):
        return unavailable()
    item.token_digest = digest(new_raw)
    item.email_digest = mailbox_digest(user, item.token_digest, code)
    item.replacement_expires_at = min(item.expires_at, now + timedelta(minutes=5))
    item.save(update_fields=['token_digest','email_digest','replacement_expires_at'])
    challenge.delete()
    logger.info('Approved recovery replacement started request_id=%s user_id=%s', item.pk, user.pk)
    return reply({'mfa_required': True, 'challenge': new_raw, 'replacement_email_required': True, 'expires_in': 300}, 202)


@sensitive_variables("new_password")
@transaction.atomic
def complete_replacement(raw, code, *, email_stage=False, new_password=None):
    if not raw_valid(raw):
        return invalid()
    hashed = digest(raw)
    candidate = Recovery.objects.filter(token_digest=hashed, status='APPROVED').first()
    item, user, device = lock_approved(candidate)
    now = timezone.now()
    if not item or not device or item.token_digest != hashed or not item.replacement_expires_at or item.replacement_expires_at <= now:
        return invalid()
    if limited(device, now):
        return reply({'detail': 'Too many verification attempts. Try again later.'}, 429)
    security_lock = AccountSecurityLock.objects.select_for_update().filter(pk=item.security_incident_id).first() if item.security_incident_id else None
    password_required = bool(security_lock and security_lock.requires_password_reset)
    if email_stage:
        if not item.email_digest or item.replacement_secret:
            return invalid()
        if not code_valid(code) or not constant_time_compare(item.email_digest, mailbox_digest(user, hashed, code)):
            return failed_code(device, now)
        try:
            box = cipher()
            item.replacement_secret = box.encrypt(pyotp.random_base32().encode()).decode()
            result = enrollment_payload(user, SimpleNamespace(encrypted_secret=item.replacement_secret), box)
        except (ValueError, InvalidToken):
            return unavailable()
        new_raw = secrets.token_urlsafe(32)
        item.token_digest = digest(new_raw)
        item.email_digest = ''
        item.replacement_expires_at = min(item.expires_at, now + timedelta(minutes=5))
        item.save(update_fields=['replacement_secret','token_digest','email_digest','replacement_expires_at'])
        result.update(challenge=new_raw, replacement_totp_required=True, replacement_password_required=password_required)
        return reply(result, 202)
    if item.email_digest or not item.replacement_secret:
        return invalid()
    try:
        totp = pyotp.TOTP(cipher().decrypt(item.replacement_secret.encode()).decode())
    except (ValueError, InvalidToken):
        return unavailable()
    counter = int(now.timestamp()) // totp.interval
    step = next((s for s in (counter, counter-1, counter+1) if code_valid(code) and constant_time_compare(totp.generate_otp(s), code)), None)
    if step is None:
        return failed_code(device, now)
    if password_required:
        try:
            if not isinstance(new_password, str) or not 14 <= len(new_password) <= 128 or check_password(new_password, user.password):
                raise ValidationError("Choose a different password of 14–128 characters.")
            validate_password(new_password, user)
        except ValidationError as exc:
            return reply({"detail": " ".join(exc.messages)}, 400)
        user.set_password(new_password)
        user.save(update_fields=["password"])
    # Atomic cutover: keep old authenticator intact until new TOTP proof succeeds.
    device.encrypted_secret = item.replacement_secret
    device.confirmed_at, device.last_counter = now, step
    device.failure_count, device.failure_window_started = 0, None
    device.save(update_fields=['encrypted_secret','confirmed_at','last_counter','failure_count','failure_window_started'])
    device.recovery_codes.all().delete()
    AuthSession.objects.filter(user=user, revoked_at__isnull=True).update(revoked_at=now)
    RefreshToken.objects.filter(user=user, revoked_at__isnull=True).update(revoked_at=now)
    MfaLoginChallenge.objects.filter(user=user).delete()
    Recovery.objects.filter(user=user, status__in=['PENDING_EMAIL','PENDING_REVIEW','PENDING_APPROVAL','APPROVED']).exclude(pk=item.pk).update(
        status='EXPIRED', email_digest='', replacement_secret='', replacement_expires_at=None)
    item.status, item.completed_at = 'COMPLETED', now
    item.replacement_secret, item.email_digest, item.replacement_expires_at = '', '', None
    item.save(update_fields=['status','completed_at','replacement_secret','email_digest','replacement_expires_at'])
    if item.security_incident_id:
        incident = AccountSecurityLock.objects.select_for_update().get(pk=item.security_incident_id)
        incident.authenticator_reset_at = now
        incident.status = 'LOCKED'
        incident.revision += 1
        incident.history = [*incident.history, {'action': 'AUTHENTICATOR_REPLACED', 'actor_id': user.pk,
            'at': now.isoformat(), 'note': 'New authenticator verified; independent unlock still required.'}]
        incident.save(update_fields=['authenticator_reset_at','status','revision','history'])
    logger.info('Approved recovery completed request_id=%s user_id=%s', item.pk, user.pk)
    # No JWT here. Normal fresh password + new TOTP login issues a new batch of backup codes.
    return reply({'mfa_required': True, 'recovery_completed': True, 'account_remains_locked': bool(item.security_incident_id)}, 202)
