from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('accounts', '0028_platform_operator_recovery')]
    operations = [migrations.CreateModel(name='BreakGlassCodeUse', fields=[
        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
        ('digest', models.CharField(editable=False, max_length=64, unique=True)),
        ('used_at', models.DateTimeField(auto_now_add=True)),
        ('recovery', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
            related_name='break_glass_uses', to='accounts.platformoperatorrecovery')),
    ])]
