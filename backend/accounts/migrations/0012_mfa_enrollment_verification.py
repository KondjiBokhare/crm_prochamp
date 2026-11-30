from django.db import migrations, models


def discard_old_challenges(apps, schema_editor):
    apps.get_model("accounts", "MfaLoginChallenge").objects.all().delete()


class Migration(migrations.Migration):
    dependencies = [("accounts", "0011_totp_authentication")]
    operations = [
        migrations.AddField(model_name="totpdevice", name="enrollment_email_sent_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="mfaloginchallenge", name="enrollment_email_digest", field=models.CharField(blank=True, default="", editable=False, max_length=64)),
        migrations.RunPython(discard_old_challenges, migrations.RunPython.noop),
    ]
