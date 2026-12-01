import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('crm', '0006_checkout_allocation')]
    operations = [migrations.CreateModel(name='RazorpayAttempt', fields=[
        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
        ('receipt', models.CharField(max_length=50, unique=True)),
        ('key_id', models.CharField(max_length=100)),
        ('amount', models.PositiveBigIntegerField()),
        ('gateway_order_id', models.CharField(blank=True, max_length=80, null=True, unique=True)),
        ('gateway_payment_id', models.CharField(blank=True, max_length=80, null=True, unique=True)),
        ('state', models.CharField(choices=[('CREATING', 'Creation unresolved'), ('READY', 'Gateway order created'), ('PAID', 'Verified capture')], max_length=12)),
        ('created_at', models.DateTimeField(auto_now_add=True)),
        ('updated_at', models.DateTimeField(auto_now=True)),
        ('allocation', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='razorpay_attempt', to='crm.checkoutallocation')),
    ])]
