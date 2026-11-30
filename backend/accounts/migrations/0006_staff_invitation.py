from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('accounts', '0005_organization_admin_invitation')]
    operations = [
        migrations.CreateModel(name='StaffInvitation', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('email', models.EmailField(max_length=254)),
            ('name', models.CharField(max_length=150)),
            ('role', models.CharField(max_length=20, choices=[('ADMIN', 'Admin'), ('PLATFORM_ADMIN', 'Platform Admin'), ('CUSTOMER', 'Customer'), ('SALES', 'Sales'), ('MARKETING', 'Marketing'), ('SUPPORT', 'Support'), ('OPERATIONS', 'Operations'), ('MANAGEMENT', 'Management'), ('ANALYST', 'Analyst')])),
            ('permissions', models.JSONField(blank=True, default=list)),
            ('token_digest', models.CharField(editable=False, max_length=64, unique=True)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('expires_at', models.DateTimeField()),
            ('accepted_at', models.DateTimeField(blank=True, null=True)),
            ('revoked_at', models.DateTimeField(blank=True, null=True)),
            ('organization', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='staff_invitations', to='accounts.organization')),
            ('created_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='issued_staff_invitations', to=settings.AUTH_USER_MODEL)),
            ('accepted_user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='accepted_staff_invitations', to=settings.AUTH_USER_MODEL)),
        ], options={'ordering': ['-created_at']}),
        migrations.AddConstraint(model_name='staffinvitation', constraint=models.UniqueConstraint(fields=('organization', 'email'), condition=models.Q(accepted_at__isnull=True, revoked_at__isnull=True), name='one_pending_staff_invite')),
    ]
