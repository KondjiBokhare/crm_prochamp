from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('accounts', '0025_staff_account_remediation')]
    operations = [
        migrations.AddField(model_name='accountsecuritylock', name='requires_password_reset', field=models.BooleanField(default=False)),
        migrations.CreateModel(name='StaffAccountRestoration', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('requested_at', models.DateTimeField(auto_now_add=True)),
            ('request_note', models.CharField(max_length=500)),
            ('account_digest', models.CharField(max_length=64, editable=False)),
            ('status', models.CharField(default='PENDING_APPROVAL', max_length=24)),
            ('decided_at', models.DateTimeField(blank=True, null=True)),
            ('decision_note', models.CharField(blank=True, max_length=500)),
            ('remediation', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='restorations', to='accounts.staffaccountremediation')),
            ('requested_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ('recovery_lock', models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to='accounts.accountsecuritylock')),
        ], options={'constraints': [models.UniqueConstraint(fields=('remediation',), condition=models.Q(status='PENDING_APPROVAL'), name='one_pending_staff_restoration'),
                                    models.UniqueConstraint(fields=('remediation',), condition=models.Q(status='APPROVED'), name='one_applied_staff_restoration')]}),
    ]
