from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('crm', '0008_razorpay_webhook_receipt')]
    operations = [
        migrations.AlterField(model_name='stockmovement', name='movement_type',
            field=models.CharField(max_length=20, choices=[('ADJUSTMENT', 'Manual adjustment'), ('RESTOCK', 'Restock'), ('DAMAGE', 'Damaged / written off'), ('RETURN', 'Returned stock'), ('COUNT_CORRECTION', 'Stock count correction'), ('CHECKOUT_COD', 'Cash on delivery allocation'), ('CHECKOUT_HOLD', 'Checkout stock reservation'), ('CHECKOUT_RELEASE', 'Expired reservation release'), ('CHECKOUT_CANCEL', 'Approved COD cancellation release')])),
    ]
