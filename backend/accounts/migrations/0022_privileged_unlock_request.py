from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('accounts', '0021_privileged_credential_recovery')]
    operations = [migrations.CreateModel(name='PrivilegedUnlockRequest', fields=[
        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
        ('requested_at', models.DateTimeField(auto_now_add=True)),
        ('request_note', models.CharField(max_length=500)),
        ('credential_digest', models.CharField(editable=False, max_length=64)),
        ('status', models.CharField(default='PENDING_APPROVAL', max_length=24)),
        ('decided_at', models.DateTimeField(blank=True, null=True)),
        ('decision_note', models.CharField(blank=True, max_length=500)),
        ('recovery', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='unlock_requests', to='accounts.privilegedcredentialrecovery')),
        ('requested_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
        ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
    ], options={'constraints':[models.UniqueConstraint(fields=('recovery',), condition=models.Q(status='PENDING_APPROVAL'), name='one_pending_privileged_unlock')]})]
