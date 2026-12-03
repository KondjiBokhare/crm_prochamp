"""Preference-aware email copies of explicitly addressed customer notifications.

No network calls in approval transactions. A worker claims each delivery once;
ambiguous provider failures are not blindly retried.
"""
import logging
from django.conf import settings
from django.core.mail import send_mail
from django.db.models.functions import Lower
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone
from accounts.email_utils import send_with_google_apps_script
from accounts.models import User
from .models import CustomerNotificationEmail as Delivery, Notification

logger = logging.getLogger(__name__)
# Only actual persisted, explicitly addressed customer notifications qualify.
# Campaign dispatch, staff broadcasts and browser-only reminders remain separate.
SOURCES = frozenset({'order-status', 'return-approval', 'support-approval', 'review-approval', 'crm-communication'})


def addresses(notification):
    if notification.audience != 'customer' or notification.source not in SOURCES:
        return set()
    if notification.recipient_email:
        return {notification.recipient_email.strip().lower()}
    if not isinstance(notification.recipient_emails, list):
        return set()
    return {value.strip().lower() for value in notification.recipient_emails if isinstance(value, str) and value.strip()}


def opted_in_users(notification):
    return User.objects.filter(organization_id=notification.organization_id, role=User.Role.CUSTOMER,
        is_active=True, is_staff=False, is_superuser=False, security_locked_at__isnull=True,
        crm_profile__email_updates=True).annotate(email_normalized=Lower('email'))


@receiver(post_save, sender=Notification, dispatch_uid='crm.customer_notification_email')
def queue_customer_email(sender, instance, created, raw=False, **kwargs):
    if raw or not created or not settings.CUSTOMER_NOTIFICATION_EMAIL_ENABLED:
        return
    recipients = addresses(instance)
    if not recipients:
        return
    # Bounded queries even for a large explicit recipient list.
    recipients = sorted(recipients)
    for start in range(0, len(recipients), 500):
        users = opted_in_users(instance).filter(email_normalized__in=recipients[start:start+500])
        Delivery.objects.bulk_create([
            Delivery(notification=instance, recipient=user, recipient_email=user.email)
            for user in users
        ], ignore_conflicts=True)


def send_customer_email(user, notification):
    # Fixed subject, plain text body; no untrusted links or credentials.
    subject = 'TechGear account notification'
    message = ('You have a new notification in your TechGear account. Open your account to read it.'
               if notification.source == 'crm-communication' else
               f'{notification.title}\n\n{notification.message}\n\nOpen your TechGear account to view this notification.')
    if settings.EMAIL_PROVIDER == 'apps_script':
        send_with_google_apps_script(user, subject, message)
    elif settings.EMAIL_PROVIDER == 'smtp':
        if send_mail(subject, message, settings.DEFAULT_FROM_EMAIL, [user.email], fail_silently=False) != 1:
            raise RuntimeError('Email backend did not accept the message.')
    else:
        raise RuntimeError('Unsupported email provider.')


def process_pending(limit=50):
    if not settings.CUSTOMER_NOTIFICATION_EMAIL_ENABLED:
        return 0
    count = 0
    ids = list(Delivery.objects.filter(status=Delivery.Status.PENDING).order_by('pk').values_list('pk', flat=True)[:limit])
    for pk in ids:
        if not Delivery.objects.filter(pk=pk, status=Delivery.Status.PENDING).update(status=Delivery.Status.SENDING, updated_at=timezone.now()):
            continue
        row = Delivery.objects.select_related('notification').filter(pk=pk).first()
        if not row:
            continue
        notification = row.notification
        # Recheck current preference, identity and tenant immediately before sending.
        user = opted_in_users(notification).filter(pk=row.recipient_id, email=row.recipient_email).first()
        status = Delivery.Status.SKIPPED
        if user and user.email.strip().lower() in addresses(notification):
            try:
                send_customer_email(user, notification)
                status = Delivery.Status.SENT
            except Exception:
                status = Delivery.Status.FAILED
                logger.warning('Customer notification email failed or uncertain; delivery ID %s.', pk)
        Delivery.objects.filter(pk=pk, status=Delivery.Status.SENDING).update(status=status, updated_at=timezone.now())
        count += 1
    return count
