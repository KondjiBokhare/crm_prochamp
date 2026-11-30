import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('accounts', '0004_platform_admin_role')]
    operations = [
        migrations.CreateModel(
            name='OrganizationAdminInvitation',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('email', models.EmailField(max_length=254)),
                ('token_digest', models.CharField(editable=False, max_length=64, unique=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('expires_at', models.DateTimeField()),
                ('accepted_at', models.DateTimeField(blank=True, null=True)),
                ('revoked_at', models.DateTimeField(blank=True, null=True)),
                ('accepted_user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='accepted_admin_invitations', to=settings.AUTH_USER_MODEL)),
                ('created_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='issued_admin_invitations', to=settings.AUTH_USER_MODEL)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='admin_invitations', to='accounts.organization')),
            ],
            options={'ordering': ['-created_at'], 'verbose_name': 'Organization admin invitation', 'verbose_name_plural': 'Organization admin invitations'},
        ),
        migrations.AddConstraint(model_name='organizationadmininvitation', constraint=models.UniqueConstraint(condition=models.Q(accepted_at__isnull=True, revoked_at__isnull=True), fields=('organization',), name='one_pending_org_admin_invite')),
    ]
