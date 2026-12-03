# Local PostgreSQL real email delivery

Default remains file-based. Production and SQLite settings are unchanged. Add these variables to the ignored backend `.env` (do not commit credentials):

```dotenv
LOCAL_SMTP_ENABLED=true
LOCAL_SMTP_EMAIL=your-test-account@gmail.com
LOCAL_SMTP_APP_PASSWORD=your-app-password
CUSTOMER_NOTIFICATION_EMAIL_ENABLED=true
```

Use a Gmail account with two-step verification and an app password. Restart local backend processes after changes. Keep the notification worker stopped initially. This opt-in applies to all local Django email, including OTP, invitations and recovery; use accounts you control. Set `LOCAL_SMTP_ENABLED=false` for automated tests.

Check queue counts without sending anything:

```bash
python manage.py shell --settings=config.local_postgres_settings -c "from crm.models import CustomerNotificationEmail as D; from django.db.models import Count; print(list(D.objects.values('status').annotate(total=Count('id')).order_by('status')))"
```

Only start `deliver_customer_notifications --watch` after reviewing pending destinations and confirming authorization. Do not reset SENT/FAILED/SENDING rows. Previous file-based SENT records are not proof of real delivery. Existing preference checks and in-app notifications are unchanged. Test a new event with your own opted-in customer and then opt-out using a separate new event. SMTP acceptance is not proof of inbox delivery. Roll back with `LOCAL_SMTP_ENABLED=false` and restart all backend processes, including workers.
