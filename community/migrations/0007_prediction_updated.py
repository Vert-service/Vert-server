import django.utils.timezone
from django.db import migrations, models
from django.db.models import F


def backfill(apps, schema_editor):
    # 이미 있는 예측은 수정 이력을 알 수 없으므로 처음 만든 시각을 그대로 쓴다
    apps.get_model('community', 'Prediction').objects.update(updated=F('created'))


class Migration(migrations.Migration):

    dependencies = [
        ('community', '0006_pathrun_savedpath'),
    ]

    operations = [
        migrations.AddField(
            model_name='prediction',
            name='updated',
            field=models.DateTimeField(auto_now=True, default=django.utils.timezone.now),
            preserve_default=False,
        ),
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
