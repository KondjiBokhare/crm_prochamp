from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [('crm', '0009_checkout_cancel_movement')]
    operations = [migrations.CreateModel(name='RazorpayRefund', fields=[
        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
        ('receipt', models.CharField(max_length=50, unique=True)),
        ('amount', models.PositiveBigIntegerField()),
        ('gateway_refund_id', models.CharField(blank=True, max_length=80, null=True, unique=True)),
        ('state', models.CharField(choices=[('QUEUED','Authorized'),('CREATING','Creation uncertain'),('PENDING','Gateway pending'),('PROCESSED','Refund and cancellation completed'),('REVIEW','Operator review required')], default='QUEUED', max_length=12)),
        ('next_attempt_at', models.DateTimeField(default=django.utils.timezone.now)),
        ('created_at', models.DateTimeField(auto_now_add=True)),
        ('updated_at', models.DateTimeField(auto_now=True)),
        ('attempt', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='refund', to='crm.razorpayattempt')),
        ('approval', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='refund', to='crm.businessapprovalrequest')),
    ]), migrations.AlterField(model_name='stockmovement', name='movement_type',
        field=models.CharField(max_length=20, choices=[('ADJUSTMENT', 'Manual adjustment'), ('RESTOCK', 'Restock'), ('DAMAGE', 'Damaged / written off'), ('RETURN', 'Returned stock'), ('COUNT_CORRECTION', 'Stock count correction'), ('CHECKOUT_COD', 'Cash on delivery allocation'), ('CHECKOUT_HOLD', 'Checkout stock reservation'), ('CHECKOUT_RELEASE', 'Expired reservation release'), ('CHECKOUT_CANCEL', 'Approved cancellation release')]))]
