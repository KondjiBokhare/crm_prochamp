from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('accounts', '0017_account_security_lock')]
    operations = [
        migrations.AddField(model_name='accountrecoveryrequest', name='security_incident', field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='recovery_requests', to='accounts.accountsecuritylock')),
        migrations.AddField(model_name='accountsecuritylock', name='requires_authenticator_reset', field=models.BooleanField(default=False)),
        migrations.AddField(model_name='accountsecuritylock', name='authenticator_reset_at', field=models.DateTimeField(blank=True, null=True)),
    ]
