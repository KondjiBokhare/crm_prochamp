from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
from crm.audit_integrity_v1 import GENESIS, derive_key, head_digest, record_digest


def seal_baseline(apps, schema_editor):
    # A maintenance-window baseline, not proof of pre-migration authenticity.
    Log = apps.get_model('crm', 'AuditLog')
    Head = apps.get_model('crm', 'AuditChainHead')
    alias = schema_editor.connection.alias
    key = derive_key(getattr(settings, 'AUDIT_INTEGRITY_KEY', '') or settings.SECRET_KEY)
    logs = Log.objects.using(alias)
    # Stop application and worker writers before running this migration.
    organization_ids = list(logs.order_by('organization_id').values_list('organization_id', flat=True).distinct())
    for org_id in organization_ids:
        sequence, previous = 0, GENESIS
        for row in logs.filter(organization_id=org_id).order_by('pk').iterator(chunk_size=500):
            sequence += 1
            digest = record_digest(key, row, sequence, previous)
            logs.filter(pk=row.pk).update(integrity_sequence=sequence, integrity_previous=previous, integrity_digest=digest)
            previous = digest
        Head.objects.using(alias).create(organization_id=org_id, sequence=sequence,
                                        digest=previous, signature=head_digest(key, org_id, sequence, previous))


class Migration(migrations.Migration):
    dependencies = [('crm', '0019_audit_access_actions')]
    operations = [
        migrations.AddField(model_name='auditlog', name='integrity_sequence', field=models.PositiveBigIntegerField(null=True, editable=False)),
        migrations.AddField(model_name='auditlog', name='integrity_previous', field=models.CharField(max_length=64, blank=True, default='', editable=False)),
        migrations.AddField(model_name='auditlog', name='integrity_digest', field=models.CharField(max_length=64, blank=True, default='', editable=False)),
        migrations.CreateModel(name='AuditChainHead', fields=[
            ('organization', models.OneToOneField(to='accounts.organization', on_delete=django.db.models.deletion.CASCADE, primary_key=True, serialize=False, related_name='audit_chain_head')),
            ('sequence', models.PositiveBigIntegerField(default=0, editable=False)),
            ('digest', models.CharField(max_length=64, editable=False)),
            ('signature', models.CharField(max_length=64, editable=False)),
        ]),
        migrations.AddConstraint(model_name='auditlog', constraint=models.UniqueConstraint(fields=['organization', 'integrity_sequence'], name='audit_chain_org_sequence_uniq')),
        migrations.RunPython(seal_baseline),  # deliberately irreversible: do not erase seals
    ]
