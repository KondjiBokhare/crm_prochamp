from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('accounts', '0027_temporary_admin_grant')]
    operations = [migrations.CreateModel(name='PlatformOperatorRecovery', fields=[
        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
        ('target_role', models.CharField(max_length=32)),
        ('locked_at', models.DateTimeField()),
        ('reason', models.CharField(max_length=500)),
        ('containment_summary', models.JSONField(default=dict)),
        ('review_note', models.CharField(blank=True, max_length=500)),
        ('recovered_at', models.DateTimeField(blank=True, null=True)),
        ('target', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='platform_operator_recoveries', to=settings.AUTH_USER_MODEL)),
        ('reviewer', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
    ], options={'constraints': [models.UniqueConstraint(fields=('target',), condition=models.Q(recovered_at__isnull=True), name='one_open_platform_operator_recovery')]})]
