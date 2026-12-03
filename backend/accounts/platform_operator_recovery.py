"""Private operator-console services. No HTTP entry point or recovery bearer token."""
import logging
from datetime import timedelta

import pyotp
from django.contrib.auth.hashers import check_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from .mfa_service import cipher, password_digest
from .models import (AuthSession, MfaLoginChallenge, OrganizationAdminInvitation,
                     PlatformOperatorRecovery, PrivilegedCredentialRecovery, PrivilegedUnlockRequest,
                     RefreshToken, StaffAccessRollback, StaffAccountRemediation,
                     StaffAccountRestoration, TemporaryAdminGrant, TotpDevice, User)
from .platform_mfa import verify_platform_totp

logger = logging.getLogger(__name__)
ROLES = (User.Role.PLATFORM_ADMIN, User.Role.PLATFORM_SECURITY_OFFICER)


class RecoveryError(Exception):
    pass


def eligible(user):
    # Containment must also work when the platform control plane is disabled.
    return bool(user and user.role in ROLES and user.is_active and user.is_staff
                and not user.is_superuser and user.organization_id is None)


def note_value(note):
    if not isinstance(note, str) or not 1 <= len(note.strip()) <= 500:
        raise RecoveryError('A nonempty reason of at most 500 characters is required.')
    return note.strip()


def opposite(role):
    return ROLES[1] if role == ROLES[0] else ROLES[0]


def retire_sessions(user_id, now):
    count = AuthSession.objects.filter(user_id=user_id, revoked_at__isnull=True).update(revoked_at=now)
    RefreshToken.objects.filter(user_id=user_id, revoked_at__isnull=True).update(revoked_at=now)
    MfaLoginChallenge.objects.filter(user_id=user_id).delete()
    return count


def retire_open_authorizations(target, now):
    """Do not allow a compromised operator's unfinished authority to revive on recovery."""
    involvement = Q(requested_by=target) | Q(decided_by=target)
    counts = {}
    counts['invitations'] = OrganizationAdminInvitation.objects.filter(
        created_by=target, accepted_at__isnull=True, revoked_at__isnull=True).update(revoked_at=now)
    counts['credential_recoveries'] = PrivilegedCredentialRecovery.objects.filter(
        involvement, status__in=['PENDING_APPROVAL', 'AUTHORIZED', 'SETUP']).update(
            status='EXPIRED', token_digest='', encrypted_secret='', expires_at=None)
    for model in (PrivilegedUnlockRequest, StaffAccessRollback, StaffAccountRemediation, StaffAccountRestoration):
        counts[model._meta.model_name] = model.objects.filter(involvement, status='PENDING_APPROVAL').update(status='EXPIRED')
    grants = TemporaryAdminGrant.objects.filter(involvement, status__in=['PENDING_APPROVAL', 'ACTIVE'])
    # Live delegated authority must stop even after the operator is recovered.
    counts['temporary_grants'] = grants.update(status='EXPIRED')
    return counts


@transaction.atomic
def contain(target_id, reason):
    reason = note_value(reason)
    target = User.objects.select_for_update().filter(pk=target_id).first()
    if not eligible(target):
        raise RecoveryError('Only active, non-root platform operators are eligible.')
    if PlatformOperatorRecovery.objects.filter(target=target, recovered_at__isnull=True).exists():
        raise RecoveryError('An open recovery already exists; the account remains locked.')
    now = timezone.now()
    target.security_locked_at = now
    target.save(update_fields=['security_locked_at'])
    counts = retire_open_authorizations(target, now)
    counts['sessions'] = retire_sessions(target.pk, now)
    item = PlatformOperatorRecovery.objects.create(target=target, target_role=target.role,
        locked_at=now, reason=reason, containment_summary=counts)
    transaction.on_commit(lambda: logger.warning('Platform operator contained recovery_id=%s target_id=%s', item.pk, target.pk))
    return item


def validate_new_password(target, password):
    if not isinstance(password, str) or not 14 <= len(password) <= 128:
        raise RecoveryError('New password must be 14–128 characters.')
    if check_password(password, target.password):
        raise RecoveryError('New password must differ from the current password.')
    try:
        validate_password(password, target)
    except ValidationError as exc:
        raise RecoveryError('; '.join(exc.messages)) from exc


def new_authenticator_counter(secret, otp, now):
    """Check a proposed setup code without persisting or granting access."""
    if not isinstance(otp, str) or len(otp) != 6 or not otp.isascii() or not otp.isdigit():
        return None
    totp = pyotp.TOTP(secret)
    counter = int(now.timestamp()) // totp.interval
    return next((step for step in (counter, counter-1, counter+1)
                 if constant_time_compare(totp.generate_otp(step), otp)), None)


def complete(recovery_id, reviewer_id, reviewer_password, reviewer_otp, new_password,
             new_secret, new_otp, review_note, expected_digest, setup_started):
    """Rotate both credentials and release containment only after independent proof.

    A failed reviewer TOTP is committed (including its existing failure counter),
    but all successful mutations and the durable audit record share one transaction.
    """
    from .platform_admin import is_platform_identity
    review_note = note_value(review_note)
    with transaction.atomic():
        candidate = PlatformOperatorRecovery.objects.filter(pk=recovery_id).first()
        if not candidate or candidate.target_id == reviewer_id:
            raise RecoveryError('Independent opposite-role reviewer required.')
        users = {u.pk: u for u in User.objects.select_for_update().filter(
            pk__in=[candidate.target_id, reviewer_id]).order_by('pk')}
        target, reviewer = users.get(candidate.target_id), users.get(reviewer_id)
        item = PlatformOperatorRecovery.objects.select_for_update().get(pk=recovery_id)
        if (not eligible(target) or item.recovered_at or target.role != item.target_role
                or target.security_locked_at != item.locked_at or password_digest(target) != expected_digest):
            raise RecoveryError('Recovery no longer matches the locked account.')
        if not reviewer or not is_platform_identity(reviewer, opposite(target.role)):
            raise RecoveryError('An active independent opposite-role reviewer is required.')
        now = timezone.now()
        if not setup_started <= now < setup_started + timedelta(minutes=5):
            raise RecoveryError('Authenticator setup expired; start again.')
        validate_new_password(target, new_password)
        box = cipher()
        old = TotpDevice.objects.filter(user=target).first()
        if old and constant_time_compare(box.decrypt(old.encrypted_secret.encode()).decode(), new_secret):
            raise RecoveryError('A different authenticator is required.')
        valid = new_authenticator_counter(new_secret, new_otp, now)
        if valid is None:
            raise RecoveryError('Incorrect new authenticator code.')
        if not check_password(reviewer_password, reviewer.password):
            raise RecoveryError('Independent verification failed.')
        # Existing verifier consumes a fresh TOTP; its temporary proof is revoked
        # before commit and never returned to the console or browser.
        proof = verify_platform_totp(reviewer, reviewer_otp, reviewer.role)
        if proof is not None:
            AuthSession.objects.filter(pk=proof).update(revoked_at=timezone.now())
            retire_open_authorizations(target, now)
            retire_sessions(target.pk, now)
            TotpDevice.objects.filter(user=target).delete()  # cascades old recovery codes
            TotpDevice.objects.create(user=target, encrypted_secret=box.encrypt(new_secret.encode()).decode(),
                                      confirmed_at=now, last_counter=valid)
            target.set_password(new_password)
            target.security_locked_at = None
            target.save(update_fields=['password', 'security_locked_at'])
            item.reviewer, item.review_note, item.recovered_at = reviewer, review_note, now
            item.save(update_fields=['reviewer', 'review_note', 'recovered_at'])
            transaction.on_commit(lambda: logger.warning('Platform operator recovered recovery_id=%s target_id=%s reviewer_id=%s', item.pk, target.pk, reviewer.pk))
            return item
    raise RecoveryError('Independent verification failed.')
