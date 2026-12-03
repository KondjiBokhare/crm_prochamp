from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('crm', '0015_secure_replacement')]
    operations = [migrations.AddField(model_name='razorpayrefund', name='return_item',
        field=models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='refund_record', to='crm.securereturnitem'))]
