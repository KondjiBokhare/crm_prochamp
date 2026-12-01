from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('crm', '0010_razorpay_refund')]
    operations = [migrations.AlterField(model_name='ordershipment', name='status',
        field=models.CharField(max_length=24, default='PREPARING', choices=[
            ('PREPARING', 'Preparing'), ('LABEL_CREATED', 'Label created'), ('IN_TRANSIT', 'In transit'),
            ('OUT_FOR_DELIVERY', 'Out for delivery'), ('DELIVERED', 'Delivered'), ('EXCEPTION', 'Delivery exception'),
            ('RETURN_TO_SENDER', 'Return to sender'), ('CANCELLED', 'Cancelled before dispatch')]))]
