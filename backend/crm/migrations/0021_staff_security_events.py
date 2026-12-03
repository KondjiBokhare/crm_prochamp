from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('crm', '0020_audit_integrity_chain')]
    operations = [
        migrations.CreateModel(name='StaffSecurityEvent', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('actor_id', models.PositiveBigIntegerField()),
            ('kind', models.CharField(max_length=32)),
            ('window_start', models.DateTimeField()),
            ('last_seen', models.DateTimeField()),
            ('event_count', models.PositiveBigIntegerField(default=1)),
            ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='staff_security_events', to='accounts.organization')),
        ], options={
            'constraints': [models.UniqueConstraint(fields=['organization', 'actor_id', 'kind', 'window_start'], name='staff_security_window_uniq')],
            'indexes': [models.Index(fields=['organization', 'last_seen'], name='staff_security_org_seen_idx')],
        }),
    ]
