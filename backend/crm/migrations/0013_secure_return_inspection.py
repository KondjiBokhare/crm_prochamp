from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('crm', '0012_secure_return_item')]
    operations = [
        migrations.AlterField(model_name='orderreturnrequest', name='status', field=models.CharField(max_length=20, default='REQUESTED', choices=[('REQUESTED','Requested'),('APPROVED','Approved'),('REJECTED','Rejected'),('ITEM_RECEIVED','Item received'),('INSPECTED','Inspected'),('REFUND_PENDING','Refund pending'),('CLOSED','Closed')])),
        migrations.CreateModel(name='SecureReturnReceipt', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('reference', models.CharField(max_length=120)), ('quantity', models.PositiveIntegerField()),
            ('serial_mode', models.CharField(max_length=16, choices=[('SERIALIZED','Serialized'),('NON_SERIALIZED','Non-serialized')])),
            ('serial_numbers', models.JSONField(default=list)), ('created_at', models.DateTimeField(auto_now_add=True)),
            ('item', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='warehouse_receipt', to='crm.securereturnitem')),
            ('approval', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='crm.businessapprovalrequest')),
            ('organization', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='accounts.organization')),
        ], options={'constraints': [models.UniqueConstraint(fields=['organization','reference'],name='crm_return_receipt_ref_unique'),models.CheckConstraint(condition=models.Q(quantity__gt=0),name='crm_return_receipt_qty_positive')]}),
        migrations.CreateModel(name='SecureReturnInspection', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('reference', models.CharField(max_length=120)), ('identity_reference', models.CharField(max_length=120)),
            ('saleable_quantity', models.PositiveIntegerField()), ('damaged_quantity', models.PositiveIntegerField()), ('hold_quantity', models.PositiveIntegerField()),
            ('findings', models.CharField(max_length=1000)), ('created_at', models.DateTimeField(auto_now_add=True)),
            ('receipt', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='inspection', to='crm.securereturnreceipt')),
            ('approval', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='crm.businessapprovalrequest')),
        ]),
    ]
