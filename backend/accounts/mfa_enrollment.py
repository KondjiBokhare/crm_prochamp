"""Independent mailbox proof before displaying a new authenticator secret."""
import logging
import secrets
from django.conf import settings
from django.core.mail import send_mail
from django.utils.crypto import salted_hmac
from .email_utils import send_with_google_apps_script

logger = logging.getLogger(__name__)


def new_email_code():
    return f"{secrets.randbelow(1000000):06d}"


def email_code_digest(user, token_digest, code):
    return salted_hmac("techgear.mfa.enrollment.email", f"{user.pk}:{user.email}:{token_digest}:{code}", algorithm="sha256").hexdigest()


def deliver_enrollment_code(user, code):
    subject = "TechGear authenticator setup verification"
    message = (f"Your one-time authenticator setup code is: {code}\n\n"
               "It expires in five minutes. Do not share it. If you did not request setup, contact your administrator.")
    try:
        if settings.EMAIL_PROVIDER == "apps_script":
            send_with_google_apps_script(user, subject, message)
            return True
        if settings.EMAIL_PROVIDER == "smtp":
            return send_mail(subject, message, settings.DEFAULT_FROM_EMAIL, [user.email], fail_silently=False) == 1
    except Exception:
        # Do not log a provider exception, message body, or verification code.
        logger.warning("Authenticator enrollment email delivery failed for user ID %s", user.pk)
    return False
