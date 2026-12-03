from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('accounts', '0020_privileged_account_incident')]
    operations = [migrations.CreateModel(name='PrivilegedCredentialRecovery', fields=[
        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
        ('requested_at', models.DateTimeField(auto_now_add=True)),
        ('request_note', models.CharField(max_length=500)),
        ('decided_at', models.DateTimeField(blank=True, null=True)),
        ('decision_note', models.CharField(blank=True, max_length=500)),
        ('status', models.CharField(default='PENDING_APPROVAL', max_length=24)),
        ('account_digest', models.CharField(editable=False, max_length=64)),
        ('locked_at', models.DateTimeField()),
        ('token_digest', models.CharField(blank=True, db_index=True, editable=False, max_length=64)),
        ('encrypted_secret', models.TextField(blank=True, editable=False)),
        ('expires_at', models.DateTimeField(blank=True, null=True)),
        ('failure_count', models.PositiveSmallIntegerField(default=0)),
        ('completed_at', models.DateTimeField(blank=True, null=True)),
        ('incident', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='credential_recoveries', to='accounts.privilegedaccountincident')),
        ('requested_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
        ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
    ])]
