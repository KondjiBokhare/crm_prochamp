from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [('crm', '0007_razorpay_attempt')]
    operations = [
        migrations.AddField(model_name='razorpayattempt', name='last_checked_at',
            field=models.DateTimeField(blank=True, null=True)),
        migrations.CreateModel(name='RazorpayWebhookReceipt', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('event_id', models.CharField(max_length=128, unique=True)),
            ('body_digest', models.CharField(max_length=64, unique=True)),
            ('key_id', models.CharField(max_length=100)),
            ('event_type', models.CharField(max_length=32)),
            ('gateway_order_id', models.CharField(max_length=80)),
            ('gateway_payment_id', models.CharField(max_length=80)),
            ('state', models.CharField(choices=[('PENDING', 'Pending'), ('DONE', 'Processed'), ('REVIEW', 'Needs review')], default='PENDING', max_length=12)),
            ('attempts', models.PositiveIntegerField(default=0)),
            ('next_attempt_at', models.DateTimeField(default=django.utils.timezone.now)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
        ], options={'indexes': [models.Index(fields=['state', 'next_attempt_at'], name='crm_rzp_inbox_due_idx')]}),
    ]
