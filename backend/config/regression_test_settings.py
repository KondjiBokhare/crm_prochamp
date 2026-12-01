"""Only for the pre-quota regression suite; quota behavior has dedicated tests."""
import sys
from .local_settings import *  # noqa: F403,F401

if len(sys.argv) < 2 or sys.argv[1] != 'test':
    raise RuntimeError('Regression test settings can only run the Django test command.')
ACTION_QUOTA_ENABLED = False

# Existing password-only fixtures; dedicated MFA tests explicitly enable the policy.
STAFF_TOTP_REQUIRED = False
CUSTOMER_EMAIL_OTP_REQUIRED = False
# Legacy direct-write fixtures; pilot approval tests explicitly enable the policy.
CATEGORY_CREATE_APPROVAL_REQUIRED = False

# Legacy non-MFA fixtures; dedicated action MFA tests enable this explicitly.
ACTION_STEP_UP_REQUIRED = False
