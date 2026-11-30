from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('accounts', '0018_locked_account_recovery')]
    operations = [
        migrations.AlterField(
            model_name='user', name='role',
            field=models.CharField(max_length=32, default='CUSTOMER', choices=[
                ('ADMIN', 'Admin'), ('PLATFORM_ADMIN', 'Platform Admin'),
                ('PLATFORM_SECURITY_OFFICER', 'Platform Security Officer'),
                ('CUSTOMER', 'Customer'), ('SALES', 'Sales'),
                ('MARKETING', 'Marketing'), ('SUPPORT', 'Support'),
                ('OPERATIONS', 'Operations'), ('MANAGEMENT', 'Management'),
                ('ANALYST', 'Analyst'), ('FINANCE', 'Finance'),
            ]),
        ),
    ]
