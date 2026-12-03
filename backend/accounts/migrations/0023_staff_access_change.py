from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('accounts', '0022_privileged_unlock_request')]
    operations = [migrations.CreateModel(name='StaffAccessChange', fields=[
        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
        ('before', models.JSONField()),
        ('after', models.JSONField()),
        ('created_at', models.DateTimeField(auto_now_add=True)),
        ('organization', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='accounts.organization')),
        ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
        ('target', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
    ], options={'indexes': [models.Index(fields=['organization', 'actor', 'created_at'], name='staff_access_org_actor_idx')]})]
