from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('accounts', '0030_customer_email_login')]
    operations = [
        migrations.CreateModel(
            name='OrganizationSecurityInvitation',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('email', models.EmailField(max_length=254)),
                ('name', models.CharField(max_length=150)),
                ('request_note', models.CharField(max_length=500)),
                ('decision_note', models.CharField(blank=True, default='', max_length=500)),
                ('status', models.CharField(choices=[(s, s) for s in ('PENDING','AUTHORIZED','REJECTED','EXPIRED','ACCEPTED')], default='PENDING', max_length=16)),
                ('token_digest', models.CharField(blank=True, editable=False, max_length=64, null=True, unique=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('decided_at', models.DateTimeField(blank=True, null=True)),
                ('expires_at', models.DateTimeField()),
                ('accepted_at', models.DateTimeField(blank=True, null=True)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='accounts.organization')),
                ('requested_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('accepted_user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ], options={'ordering': ['-pk']},
        ),
        migrations.AddConstraint(model_name='organizationsecurityinvitation', constraint=models.UniqueConstraint(fields=['organization'], condition=models.Q(status__in=['PENDING','AUTHORIZED']), name='one_open_org_security_invite')),
    ]
