"""Exceptional console recovery, requiring root MFA and two offline one-use codes.

The infrastructure operator is trusted. No web endpoint and no root login enablement.
"""
import hashlib
import logging
import re
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import check_password
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from .admin_sites import root_identity
from .mfa_service import cipher, password_digest
from .models import AuthSession, BreakGlassCodeUse, PlatformOperatorRecovery, TotpDevice, User
from .platform_mfa import verify_platform_totp
from .platform_operator_recovery import (RecoveryError, eligible, new_authenticator_counter,
    note_value, opposite, retire_open_authorizations, retire_sessions, validate_new_password)

logger = logging.getLogger(__name__)
HEX = re.compile(r'[0-9a-f]{64}')


def configured_digests():
    a = settings.BREAK_GLASS_CODE_A_SHA256
    b = settings.BREAK_GLASS_CODE_B_SHA256
    if (not settings.BREAK_GLASS_ENABLED or not HEX.fullmatch(a) or not HEX.fullmatch(b) or a == b):
        raise RecoveryError('Emergency recovery is disabled or its offline credential configuration is invalid.')
    return a, b


def check_codes(code_a, code_b):
    expected = configured_digests()
    if not all(isinstance(c, str) and HEX.fullmatch(c) for c in (code_a, code_b)):
        raise RecoveryError('Emergency credentials rejected.')
    actual = tuple(hashlib.sha256(c.encode('ascii')).hexdigest() for c in (code_a, code_b))
    if not all(constant_time_compare(a, b) for a, b in zip(actual, expected)):
        raise RecoveryError('Emergency credentials rejected.')
    if BreakGlassCodeUse.objects.filter(digest__in=actual).exists():
        raise RecoveryError('Emergency credentials already consumed.')
    return actual


def verify_incident(item, target, peers, expected_digest):
    if (not eligible(target) or item.recovered_at or item.target_role != target.role
            or target.security_locked_at != item.locked_at or password_digest(target) != expected_digest):
        raise RecoveryError('Recovery no longer matches the locked platform account.')
    opposite_peers = [p for p in peers if eligible(p) and p.role == opposite(target.role)]
    if (not opposite_peers or any(not p.security_locked_at for p in opposite_peers)
            or not all(PlatformOperatorRecovery.objects.filter(target=p, locked_at=p.security_locked_at,
                target_role=p.role, recovered_at__isnull=True).exists() for p in opposite_peers)):
        raise RecoveryError('Use normal independent recovery unless every active opposite-role operator has an open containment incident.')


def complete_break_glass(recovery_id, root_id, root_password, root_otp, code_a, code_b,
                         new_password, new_secret, new_otp, reason, expected_digest, setup_started):
    reason = note_value(reason)
    # The audit label must fit the existing field.
    if len(reason) > 480:
        raise RecoveryError('Emergency justification must be at most 480 characters.')
    with transaction.atomic():
        candidate = PlatformOperatorRecovery.objects.filter(pk=recovery_id).first()
        if not candidate or root_id == candidate.target_id:
            raise RecoveryError('Separate root identity and an open platform incident required.')
        from django.db.models import Q
        from .platform_operator_recovery import ROLES
        users = list(User.objects.select_for_update().filter(Q(role__in=ROLES) | Q(pk=root_id)).order_by('pk'))
        identities = {u.pk: u for u in users}
        target, root = identities.get(candidate.target_id), identities.get(root_id)
        item = PlatformOperatorRecovery.objects.select_for_update().get(pk=recovery_id)
        verify_incident(item, target, users, expected_digest)
        if not root or not root_identity(root) or not check_password(root_password, root.password):
            raise RecoveryError('Independent root verification failed.')
        digests = check_codes(code_a, code_b)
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
        proof = verify_platform_totp(root, root_otp, None, console_root=True)
        if proof is not None:
            AuthSession.objects.filter(pk=proof).update(revoked_at=timezone.now())
            # Unique digest prevents reuse across changed configurations or swapped custodians.
            for digest in sorted(digests):
                BreakGlassCodeUse.objects.create(digest=digest, recovery=item)
            retire_open_authorizations(target, now)
            retire_sessions(target.pk, now)
            TotpDevice.objects.filter(user=target).delete()
            TotpDevice.objects.create(user=target, encrypted_secret=box.encrypt(new_secret.encode()).decode(),
                                      confirmed_at=now, last_counter=valid)
            target.set_password(new_password)
            target.security_locked_at = None
            target.save(update_fields=['password', 'security_locked_at'])
            item.reviewer, item.review_note, item.recovered_at = root, 'BREAK-GLASS: '+reason, now
            item.save(update_fields=['reviewer', 'review_note', 'recovered_at'])
            transaction.on_commit(lambda: logger.warning('Break-glass consumed recovery_id=%s target_id=%s root_id=%s', item.pk, target.pk, root.pk))
            return item
    # Preserve failed root TOTP counters, but no rotation or credential consumption.
    raise RecoveryError('Independent root verification failed.')
