from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('accounts', '0029_break_glass_code_use')]
    operations = [
        migrations.AddField(model_name='authsession', name='customer_email_verified_at', field=models.DateTimeField(blank=True, null=True)),
        migrations.CreateModel(name='CustomerEmailLogin', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('token_digest', models.CharField(blank=True, editable=False, max_length=64, null=True, unique=True)),
            ('code_digest', models.CharField(blank=True, default='', editable=False, max_length=64)),
            ('password_digest', models.CharField(blank=True, default='', editable=False, max_length=64)),
            ('expires_at', models.DateTimeField(blank=True, null=True)),
            ('sent_at', models.DateTimeField(blank=True, null=True)),
            ('send_window_started', models.DateTimeField(blank=True, null=True)),
            ('send_count', models.PositiveSmallIntegerField(default=0)),
            ('failure_window_started', models.DateTimeField(blank=True, null=True)),
            ('failure_count', models.PositiveSmallIntegerField(default=0)),
            ('user', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='customer_email_login', to=settings.AUTH_USER_MODEL)),
        ]),
    ]
