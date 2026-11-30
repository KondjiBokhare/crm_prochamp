from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('accounts', '0015_recovery_authorization')]
    operations = [
        migrations.AlterField(model_name='accountrecoveryrequest', name='status', field=models.CharField(choices=[('PENDING_EMAIL', 'Pending email verification'), ('PENDING_REVIEW', 'Pending independent review'), ('PENDING_APPROVAL', 'Pending final security approval'), ('APPROVED', 'Approved for recovery'), ('COMPLETED', 'Recovery completed'), ('REJECTED', 'Rejected'), ('EXPIRED', 'Expired')], default='PENDING_EMAIL', max_length=20)),
        migrations.AddField(model_name='accountrecoveryrequest', name='replacement_secret', field=models.TextField(blank=True, default='', editable=False)),
        migrations.AddField(model_name='accountrecoveryrequest', name='replacement_sent_at', field=models.DateTimeField(null=True, blank=True)),
        migrations.AddField(model_name='accountrecoveryrequest', name='replacement_expires_at', field=models.DateTimeField(null=True, blank=True)),
        migrations.AddField(model_name='accountrecoveryrequest', name='completed_at', field=models.DateTimeField(null=True, blank=True)),
    ]
