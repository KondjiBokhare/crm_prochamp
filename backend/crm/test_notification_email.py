from django.core import mail
from django.test import TestCase, override_settings
from unittest.mock import patch
from accounts.models import Organization, User
from .models import CrmCustomerProfile, CustomerNotificationEmail as Delivery, Notification
from .notification_email import process_pending


@override_settings(CUSTOMER_NOTIFICATION_EMAIL_ENABLED=True, EMAIL_PROVIDER='smtp', EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class CustomerNotificationEmailTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Notification tenant')
        self.user = User.objects.create_user(email='buyer@example.com', role='CUSTOMER', organization=self.org)
        self.profile = CrmCustomerProfile.objects.create(user=self.user, email_updates=True)

    def notification(self, **changes):
        return Notification.objects.create(**{'organization':self.org,'audience':'customer','recipient_email':self.user.email,'title':'Order update','message':'Order confirmed.','source':'order-status', **changes})

    def test_opt_in_and_idempotent_worker(self):
        n = self.notification()
        self.assertEqual(Delivery.objects.count(), 1)
        self.assertEqual(process_pending(), 1)
        self.assertEqual(process_pending(), 0)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.user.email])
        self.assertEqual(Delivery.objects.get().status, 'SENT')
        self.assertTrue(Notification.objects.filter(pk=n.pk).exists())

    def test_opt_out_does_not_remove_in_app(self):
        self.profile.email_updates = False; self.profile.save(update_fields=['email_updates'])
        self.notification()
        self.assertEqual(Delivery.objects.count(), 0)
        self.assertEqual(Notification.objects.count(), 1)

    def test_opt_out_after_queue_and_wrong_tenant(self):
        self.notification()
        self.profile.email_updates = False; self.profile.save(update_fields=['email_updates'])
        self.assertEqual(process_pending(), 1)
        self.assertEqual(Delivery.objects.get().status, 'SKIPPED')
        self.profile.email_updates = True; self.profile.save(update_fields=['email_updates'])
        self.notification(organization=Organization.objects.create(name='Other tenant'))
        self.assertEqual(Delivery.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 0)

    def test_untargeted_and_staff_broadcast_not_emailed(self):
        self.notification(recipient_email='')
        self.notification(audience='crm')
        self.assertEqual(Delivery.objects.count(), 0)
        self.assertEqual(Notification.objects.count(), 2)

    def test_explicit_in_app_communication_sends_generic_alert(self):
        self.notification(source='crm-communication', recipient_email='', recipient_emails=[self.user.email], message='Private message content')
        self.assertEqual(process_pending(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertNotIn('Private message content', mail.outbox[0].body)

    def test_uncertain_failure_not_retried(self):
        self.notification()
        with patch('crm.notification_email.send_customer_email', side_effect=RuntimeError('provider failure')) as sender:
            self.assertEqual(process_pending(), 1)
            self.assertEqual(process_pending(), 0)
            self.assertEqual(sender.call_count, 1)
        self.assertEqual(Delivery.objects.get().status, 'FAILED')
