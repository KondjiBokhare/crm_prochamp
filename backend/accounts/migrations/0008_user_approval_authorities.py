from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('accounts', '0007_finance_role')]
    operations = [migrations.AddField(model_name='user', name='approval_authorities', field=models.JSONField(default=dict, blank=True))]
