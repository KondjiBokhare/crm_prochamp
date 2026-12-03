from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0003_user_crm_permissions")]
    operations = [
        migrations.AlterField(
            model_name="user", name="role",
            field=models.CharField(max_length=20, default="CUSTOMER", choices=[
                ("ADMIN", "Admin"), ("PLATFORM_ADMIN", "Platform Admin"),
                ("CUSTOMER", "Customer"), ("SALES", "Sales"),
                ("MARKETING", "Marketing"), ("SUPPORT", "Support"),
                ("OPERATIONS", "Operations"), ("MANAGEMENT", "Management"),
                ("ANALYST", "Analyst"),
            ]),
        ),
    ]
