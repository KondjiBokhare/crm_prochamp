from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('accounts', '0010_auth_session')]
    operations = [
        migrations.AddField(model_name='authsession', name='mfa_verified_at', field=models.DateTimeField(blank=True, null=True)),
        migrations.CreateModel(name='TotpDevice', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('encrypted_secret', models.TextField(editable=False)),
            ('confirmed_at', models.DateTimeField(blank=True, null=True)),
            ('last_counter', models.BigIntegerField(default=-1)),
            ('failure_count', models.PositiveSmallIntegerField(default=0)),
            ('failure_window_started', models.DateTimeField(blank=True, null=True)),
            ('user', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='totp_device', to=settings.AUTH_USER_MODEL)),
        ]),
        migrations.CreateModel(name='MfaLoginChallenge', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('token_digest', models.CharField(editable=False, max_length=64, unique=True)),
            ('password_digest', models.CharField(editable=False, max_length=64)),
            ('expires_at', models.DateTimeField()),
            ('user', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='mfa_login_challenge', to=settings.AUTH_USER_MODEL)),
        ]),
    ]
