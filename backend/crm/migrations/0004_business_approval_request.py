import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('accounts', '0030_customer_email_login'),
        ('crm', '0003_remove_productreview_crm_review_org_prod_visit_uniq_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='BusinessApprovalRequest',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('module', models.CharField(max_length=32)),
                ('action', models.CharField(max_length=32)),
                ('payload', models.JSONField()),
                ('maker_reason', models.CharField(max_length=500)),
                ('review_note', models.CharField(blank=True, max_length=500)),
                ('reviewed_at', models.DateTimeField(blank=True, null=True)),
                ('approval_note', models.CharField(blank=True, max_length=500)),
                ('decided_at', models.DateTimeField(blank=True, null=True)),
                ('status', models.CharField(choices=[('PENDING_REVIEW', 'Pending review'), ('PENDING_APPROVAL', 'Pending approval'), ('REJECTED', 'Rejected'), ('APPLIED', 'Applied')], default='PENDING_REVIEW', max_length=20)),
                ('result_id', models.PositiveBigIntegerField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('expires_at', models.DateTimeField()),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='accounts.organization')),
                ('maker', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('reviewer', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('approver', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'indexes': [models.Index(fields=['organization', 'module', 'status', 'created_at'], name='crm_approval_queue_idx')],
                'constraints': [
                    models.CheckConstraint(condition=models.Q(reviewer__isnull=True) | ~models.Q(reviewer=models.F('maker')), name='crm_approval_distinct_review'),
                    models.CheckConstraint(condition=models.Q(approver__isnull=True) | (~models.Q(approver=models.F('maker')) & ~models.Q(approver=models.F('reviewer')) & models.Q(reviewer__isnull=False)), name='crm_approval_distinct_final'),
                ],
            },
        ),
    ]
