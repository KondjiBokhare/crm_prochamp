from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('crm', '0017_customer_notification_email')]
    operations = [
        migrations.AddField(model_name='razorpaywebhookreceipt', name='gateway_refund_id',
                            field=models.CharField(blank=True, default='', max_length=80)),
        migrations.AddField(model_name='razorpayrefund', name='idempotency_key',
                            field=models.CharField(blank=True, default='', max_length=64)),
        migrations.AddField(model_name='razorpayrefund', name='recovery_attempts',
                            field=models.PositiveIntegerField(default=0)),
        migrations.AddField(model_name='razorpayrefund', name='last_diagnostic',
                            field=models.CharField(blank=True, default='', max_length=120)),
    ]
