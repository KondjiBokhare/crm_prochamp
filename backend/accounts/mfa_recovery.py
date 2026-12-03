"""Recovery credentials: 96-bit random, hashed at rest, single-use.

Call under the same account row lock as TOTP login verification.
"""
import hashlib
import re
import secrets

from .models import MfaRecoveryCode


def code_digest(device, raw):
    return hashlib.sha256(f"techgear-recovery-v1:{device.pk}:{raw}".encode()).hexdigest()


def issue_recovery_codes(device):
    if device.confirmed_at is None:
        raise ValueError("A confirmed authenticator is required.")
    # A new batch replaces every old code, including unused codes.
    device.recovery_codes.all().delete()
    codes = [secrets.token_hex(12).upper() for _ in range(10)]
    MfaRecoveryCode.objects.bulk_create([
        MfaRecoveryCode(device=device, code_digest=code_digest(device, raw)) for raw in codes
    ])
    return ["-".join(raw[i:i + 6] for i in range(0, 24, 6)) for raw in codes]


def consume_recovery_code(device, value, now):
    if device.confirmed_at is None or not isinstance(value, str) or len(value) > 40:
        return False
    raw = value.strip().replace("-", "").upper()
    if not re.fullmatch(r"[0-9A-F]{24}", raw):
        return False
    # Conditional update makes repeat consumption impossible even if a caller races.
    return device.recovery_codes.filter(code_digest=code_digest(device, raw), used_at__isnull=True).update(used_at=now) == 1
