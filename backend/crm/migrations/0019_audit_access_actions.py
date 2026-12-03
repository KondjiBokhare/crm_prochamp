from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('crm', '0018_razorpay_refund_recovery')]
    operations = [
        migrations.AlterField(
            model_name='auditlog', name='action',
            field=models.CharField(max_length=10, choices=[
                ('CREATE', 'Create'), ('UPDATE', 'Update'), ('DELETE', 'Delete'),
                ('LOGIN', 'Login'), ('LOGOUT', 'Logout'), ('READ', 'Read'), ('EXPORT', 'Export'),
            ]),
        ),
    ]
