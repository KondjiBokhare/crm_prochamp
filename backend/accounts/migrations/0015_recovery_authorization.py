from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('accounts', '0014_account_recovery_request')]
    operations = [
        migrations.AddField(model_name='user', name='security_recovery_approver', field=models.BooleanField(default=False, editable=False)),
        migrations.AlterField(model_name='accountrecoveryrequest', name='status', field=models.CharField(choices=[('PENDING_EMAIL', 'Pending email verification'), ('PENDING_REVIEW', 'Pending independent review'), ('PENDING_APPROVAL', 'Pending final security approval'), ('APPROVED', 'Approved for recovery'), ('REJECTED', 'Rejected'), ('EXPIRED', 'Expired')], default='PENDING_EMAIL', max_length=20)),
        migrations.AddField(model_name='accountrecoveryrequest', name='reviewed_by', field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='reviewed_recovery_requests', to=settings.AUTH_USER_MODEL)),
        migrations.AddField(model_name='accountrecoveryrequest', name='reviewed_at', field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='accountrecoveryrequest', name='review_note', field=models.CharField(blank=True, default='', max_length=500)),
        migrations.AddField(model_name='accountrecoveryrequest', name='decided_by', field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='decided_recovery_requests', to=settings.AUTH_USER_MODEL)),
        migrations.AddField(model_name='accountrecoveryrequest', name='decided_at', field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='accountrecoveryrequest', name='decision_note', field=models.CharField(blank=True, default='', max_length=500)),
    ]
