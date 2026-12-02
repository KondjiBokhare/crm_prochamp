from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('crm', '0011_cancelled_shipment')]
    operations = [migrations.CreateModel(name='SecureReturnItem', fields=[
        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
        ('quantity', models.PositiveIntegerField()),
        ('preferred_resolution', models.CharField(max_length=12, choices=[('REFUND', 'Refund'), ('REPLACEMENT', 'Replacement')])),
        ('allocation_line', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='return_item', to='crm.checkoutallocationline')),
        ('return_request', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='secure_item', to='crm.orderreturnrequest')),
    ], options={'constraints': [models.CheckConstraint(condition=models.Q(quantity__gt=0), name='crm_return_quantity_positive')]})]
