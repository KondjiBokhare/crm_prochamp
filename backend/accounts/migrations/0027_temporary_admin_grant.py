from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('accounts', '0026_staff_account_restoration')]
    operations = [migrations.CreateModel(name='TemporaryAdminGrant', fields=[
        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
        ('requested_at', models.DateTimeField(auto_now_add=True)),
        ('request_note', models.CharField(max_length=500)),
        ('account_digest', models.CharField(max_length=64, editable=False)),
        ('status', models.CharField(default='PENDING_APPROVAL', max_length=24)),
        ('decided_at', models.DateTimeField(blank=True, null=True)),
        ('decision_note', models.CharField(blank=True, max_length=500)),
        ('expires_at', models.DateTimeField(blank=True, null=True)),
        ('revoked_at', models.DateTimeField(blank=True, null=True)),
        ('revoke_note', models.CharField(blank=True, max_length=500)),
        ('organization', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='accounts.organization')),
        ('incident', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='accounts.privilegedaccountincident')),
        ('delegate', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='temporary_admin_grants', to=settings.AUTH_USER_MODEL)),
        ('requested_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
        ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
        ('revoked_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
    ], options={'constraints': [models.UniqueConstraint(fields=('organization',), condition=models.Q(status__in=['PENDING_APPROVAL','ACTIVE']), name='one_open_temporary_admin_grant')]})]
