from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('accounts', '0016_authenticator_replacement')]
    operations = [
        migrations.AddField(model_name='user', name='security_locked_at', field=models.DateTimeField(blank=True, editable=False, null=True)),
        migrations.CreateModel(name='AccountSecurityLock', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('locked_at', models.DateTimeField(auto_now_add=True)),
            ('lock_reason', models.CharField(max_length=500)),
            ('requested_at', models.DateTimeField(blank=True, null=True)),
            ('request_note', models.CharField(blank=True, max_length=500)),
            ('decided_at', models.DateTimeField(blank=True, null=True)),
            ('decision_note', models.CharField(blank=True, max_length=500)),
            ('unlocked_at', models.DateTimeField(blank=True, null=True)),
            ('status', models.CharField(default='LOCKED', max_length=20)),
            ('alert_sent', models.BooleanField(default=False)),
            ('unlock_alert_sent', models.BooleanField(default=False)),
            ('revision', models.PositiveIntegerField(default=1)),
            ('history', models.JSONField(default=list, editable=False)),
            ('user', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='security_locks', to=settings.AUTH_USER_MODEL)),
            ('organization', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='accounts.organization')),
            ('locked_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ('requested_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
        ]),
    ]
