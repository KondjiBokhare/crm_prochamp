from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('accounts', '0024_staff_access_rollback')]
    operations = [migrations.CreateModel(name='StaffAccountRemediation', fields=[
        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
        ('requested_at', models.DateTimeField(auto_now_add=True)),
        ('request_note', models.CharField(max_length=500)),
        ('target_role', models.CharField(max_length=32)),
        ('target_email', models.EmailField(max_length=254)),
        ('status', models.CharField(default='PENDING_APPROVAL', max_length=24)),
        ('decided_at', models.DateTimeField(null=True, blank=True)),
        ('decision_note', models.CharField(blank=True, max_length=500)),
        ('incident', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='accounts.privilegedaccountincident')),
        ('invitation', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='accounts.staffinvitation')),
        ('target', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
        ('requested_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
        ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
    ], options={'constraints': [models.UniqueConstraint(fields=('invitation',), condition=models.Q(status='PENDING_APPROVAL'), name='one_pending_staff_remediation'),
                                models.UniqueConstraint(fields=('invitation',), condition=models.Q(status='APPROVED'), name='one_applied_staff_remediation')]})]
