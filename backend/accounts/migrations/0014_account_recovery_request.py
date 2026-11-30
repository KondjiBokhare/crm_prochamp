from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import uuid


class Migration(migrations.Migration):
    dependencies = [('accounts', '0013_mfa_recovery_codes')]
    operations = [migrations.CreateModel(name='AccountRecoveryRequest', fields=[
        ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
        ('method', models.CharField(choices=[('BACKUP_CODE', 'Backup code'), ('ASSISTED', 'Assisted recovery')], max_length=16)),
        ('status', models.CharField(choices=[('PENDING_EMAIL', 'Pending email verification'), ('PENDING_REVIEW', 'Pending independent review'), ('EXPIRED', 'Expired')], default='PENDING_EMAIL', max_length=20)),
        ('token_digest', models.CharField(editable=False, max_length=64, unique=True)),
        ('email_digest', models.CharField(editable=False, max_length=64)),
        ('password_digest', models.CharField(editable=False, max_length=64)),
        ('created_at', models.DateTimeField(auto_now_add=True)),
        ('expires_at', models.DateTimeField()),
        ('verified_at', models.DateTimeField(blank=True, null=True)),
        ('organization', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='account_recovery_requests', to='accounts.organization')),
        ('user', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='account_recovery_requests', to=settings.AUTH_USER_MODEL)),
    ])]
