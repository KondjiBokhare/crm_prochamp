from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("accounts", "0012_mfa_enrollment_verification")]
    operations = [
        migrations.CreateModel(name="MfaRecoveryCode", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("code_digest", models.CharField(editable=False, max_length=64, unique=True)),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("used_at", models.DateTimeField(blank=True, null=True)),
            ("device", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="recovery_codes", to="accounts.totpdevice")),
        ]),
    ]
