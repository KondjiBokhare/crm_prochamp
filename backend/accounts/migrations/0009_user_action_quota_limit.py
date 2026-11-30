from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('accounts', '0008_user_approval_authorities')]
    operations = [migrations.AddField(model_name='user', name='action_quota_limit', field=models.PositiveSmallIntegerField(null=True, blank=True))]
