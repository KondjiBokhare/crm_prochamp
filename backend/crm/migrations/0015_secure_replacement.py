from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('crm', '0014_secure_return_disposition')]
    operations = [migrations.CreateModel(name='SecureReplacement', fields=[
        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
        ('created_at', models.DateTimeField(auto_now_add=True)),
        ('item', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='replacement', to='crm.securereturnitem')),
        ('order', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='replacement_record', to='crm.order')),
        ('approval', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='crm.businessapprovalrequest')),
        ('stock_movement', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='crm.stockmovement')),
    ]),
    migrations.AlterField(model_name='orderreturnrequest', name='status', field=models.CharField(max_length=20, default='REQUESTED', choices=[('REQUESTED', 'Requested'), ('APPROVED', 'Approved'), ('REJECTED', 'Rejected'), ('ITEM_RECEIVED', 'Item received'), ('INSPECTED', 'Inspected'), ('REFUND_PENDING', 'Refund pending'), ('REPLACEMENT_PENDING', 'Replacement pending'), ('CLOSED', 'Closed')])),
    migrations.AlterField(model_name='stockmovement', name='movement_type', field=models.CharField(max_length=20, choices=[('ADJUSTMENT', 'Manual adjustment'), ('RESTOCK', 'Restock'), ('DAMAGE', 'Damaged / written off'), ('RETURN', 'Returned stock'), ('COUNT_CORRECTION', 'Stock count correction'), ('CHECKOUT_COD', 'Cash on delivery allocation'), ('CHECKOUT_HOLD', 'Checkout stock reservation'), ('CHECKOUT_RELEASE', 'Expired reservation release'), ('CHECKOUT_CANCEL', 'Approved cancellation release'), ('REPLACEMENT_ALLOCATE', 'Approved replacement allocation')]))]
