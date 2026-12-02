from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('crm', '0013_secure_return_inspection')]
    operations = [migrations.CreateModel(name='SecureReturnDisposition', fields=[
        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
        ('reference', models.CharField(max_length=120)),
        ('saleable_quantity', models.PositiveIntegerField()), ('damaged_quantity', models.PositiveIntegerField()), ('hold_quantity', models.PositiveIntegerField()),
        ('created_at', models.DateTimeField(auto_now_add=True)),
        ('inspection', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='disposition', to='crm.securereturninspection')),
        ('approval', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='crm.businessapprovalrequest')),
        ('stock_movement', models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='crm.stockmovement')),
        ('organization', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='accounts.organization')),
        ('product', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='crm.product')),
    ], options={'constraints': [models.UniqueConstraint(fields=['organization','reference'], name='crm_return_disposition_ref_unique'),
        models.CheckConstraint(condition=models.Q(saleable_quantity__gt=0, stock_movement__isnull=False) | models.Q(saleable_quantity=0, stock_movement__isnull=True), name='crm_return_disposition_movement_match'),
        models.CheckConstraint(condition=models.Q(saleable_quantity__gt=0) | models.Q(damaged_quantity__gt=0) | models.Q(hold_quantity__gt=0), name='crm_return_disposition_nonempty')]})]
