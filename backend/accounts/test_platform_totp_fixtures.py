"""Test-only replay fixture for platform requests that advance the clock."""
from datetime import timedelta

import pyotp

from .models import TotpDevice


def consumed_platform_otp(case, user):
    """Replay a consumed counter, not an unused code in the allowed drift window."""
    totp = pyotp.TOTP(case.seeds[user.pk])
    last = TotpDevice.objects.get(user=user).last_counter
    case.assertGreaterEqual(last, 0)
    replay = totp.generate_otp(last)
    # The request helper advances by 31 seconds. Avoid accidental six-digit
    # collisions with an unconsumed counter in the accepted +/-1 window.
    for _ in range(10):
        next_counter = int((case.clock + timedelta(seconds=31)).timestamp()) // totp.interval
        if all(totp.generate_otp(step) != replay
               for step in (next_counter, next_counter - 1, next_counter + 1)
               if step > last):
            return replay
        case.clock += timedelta(seconds=totp.interval)
    case.fail("Could not construct a collision-free consumed OTP fixture")
