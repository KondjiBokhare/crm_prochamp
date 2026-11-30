from django.db import migrations, models


ROLE_CHOICES = [
    ('ADMIN', 'Admin'), ('PLATFORM_ADMIN', 'Platform Admin'),
    ('CUSTOMER', 'Customer'), ('SALES', 'Sales'),
    ('MARKETING', 'Marketing'), ('SUPPORT', 'Support'),
    ('OPERATIONS', 'Operations'), ('MANAGEMENT', 'Management'),
    ('ANALYST', 'Analyst'), ('FINANCE', 'Finance'),
]


class Migration(migrations.Migration):
    dependencies = [('accounts', '0006_staff_invitation')]
    operations = [
        migrations.AlterField(model_name='user', name='role', field=models.CharField(max_length=20, choices=ROLE_CHOICES, default='CUSTOMER')),
        migrations.AlterField(model_name='staffinvitation', name='role', field=models.CharField(max_length=20, choices=ROLE_CHOICES)),
    ]
