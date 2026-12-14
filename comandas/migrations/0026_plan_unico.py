# Plan único: los locales que tenían básico/estándar/pro pasan a "unico"

from django.db import migrations, models


def a_plan_unico(apps, schema_editor):
    apps.get_model("comandas", "Local").objects.update(plan="unico")


class Migration(migrations.Migration):

    dependencies = [
        ('comandas', '0025_aviso_privacidad'),
    ]

    operations = [
        migrations.AlterField(
            model_name='local',
            name='plan',
            field=models.CharField(choices=[('unico', 'ComandaBot')], default='unico', max_length=12),
        ),
        migrations.RunPython(a_plan_unico, migrations.RunPython.noop),
    ]
