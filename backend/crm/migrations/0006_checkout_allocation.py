import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('crm', '0005_approval_action_receipt'), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.AlterField(
            model_name='stockmovement', name='movement_type',
            field=models.CharField(max_length=20, choices=[('ADJUSTMENT', 'Manual adjustment'), ('RESTOCK', 'Restock'), ('DAMAGE', 'Damaged / written off'), ('RETURN', 'Returned stock'), ('COUNT_CORRECTION', 'Stock count correction'), ('CHECKOUT_COD', 'Cash on delivery allocation'), ('CHECKOUT_HOLD', 'Checkout stock reservation'), ('CHECKOUT_RELEASE', 'Expired reservation release')]),
        ),
        migrations.CreateModel(
            name='CheckoutAllocation',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('key', models.UUIDField()), ('fingerprint', models.CharField(max_length=64)),
                ('state', models.CharField(max_length=12, choices=[('HELD', 'Reserved (unpaid)'), ('COMMITTED', 'Allocated to order'), ('RELEASED', 'Reservation released')])),
                ('expires_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)), ('updated_at', models.DateTimeField(auto_now=True)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='accounts.organization')),
                ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('order', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='checkout_allocation', to='crm.order')),
                ('coupon', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to='crm.discountcoupon')),
            ],
            options={'constraints': [models.UniqueConstraint(fields=['organization', 'actor', 'key'], name='crm_checkout_identity_unique')], 'indexes': [models.Index(fields=['state', 'expires_at'], name='crm_checkout_expiry_idx')]},
        ),
        migrations.CreateModel(
            name='CheckoutAllocationLine',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('quantity', models.PositiveIntegerField()),
                ('allocation', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='lines', to='crm.checkoutallocation')),
                ('product', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='checkout_lines', to='crm.product')),
            ],
            options={'constraints': [models.UniqueConstraint(fields=['allocation', 'product'], name='crm_checkout_product_unique'), models.CheckConstraint(condition=models.Q(quantity__gt=0), name='crm_checkout_quantity_positive')]},
        ),
    ]
