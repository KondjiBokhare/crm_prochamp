"""Conservative redaction for known credential shapes in free-text audit descriptions.

Never pass credentials into audit logging in the first place. This is a fallback,
not a general secret detector; redact the entire description to avoid exposing
partial multi-word or quoted secrets. Structured actor/action/entity stay intact.
"""
import re

_REDACTED = '[REDACTED: possible credential in audit description]'
_CREDENTIAL = re.compile(
    r'(?i)(?:\b(?:password|passwd|pwd|(?:access|refresh|auth|session|api)[_ -]?token|'
    r'token|(?:api|secret|private|encryption)[_ -]?key|(?:client|webhook|totp|mfa)[_ -]?secret|'
    r'secret|otp|totp|(?:recovery|verification|activation|authenticator)[_ -]?code|'
    r'authorization|cookie|set-cookie|x-action-otp)[\"\']?\s*[:=]'
    r'|\bbearer\s+[A-Za-z0-9._~+/=-]+'
    r'|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----)'
)


def redact_audit_description(value):
    text = str(value or '')
    return _REDACTED if _CREDENTIAL.search(text) else text
