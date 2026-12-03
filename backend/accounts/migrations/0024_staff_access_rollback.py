from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('accounts', '0023_staff_access_change')]
    operations = [migrations.CreateModel(name='StaffAccessRollback', fields=[
        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
        ('requested_at', models.DateTimeField(auto_now_add=True)),
        ('request_note', models.CharField(max_length=500)),
        ('target_role', models.CharField(max_length=32)),
        ('status', models.CharField(default='PENDING_APPROVAL', max_length=24)),
        ('decided_at', models.DateTimeField(null=True, blank=True)),
        ('decision_note', models.CharField(blank=True, max_length=500)),
        ('incident', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='accounts.privilegedaccountincident')),
        ('change', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='rollback_requests', to='accounts.staffaccesschange')),
        ('requested_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
        ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
        ('applied_change', models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='applied_rollback', to='accounts.staffaccesschange')),
    ], options={'constraints': [models.UniqueConstraint(fields=('change',), condition=models.Q(status='PENDING_APPROVAL'), name='one_pending_staff_rollback'),
                                models.UniqueConstraint(fields=('change',), condition=models.Q(status='APPROVED'), name='one_applied_staff_rollback')]})]
