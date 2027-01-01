import django.core.validators
from django.db import migrations, models


def set_levels(apps, schema_editor):
    """The effect had a single level, which is now 50. Boards without it stay without it."""
    apps.get_model('boards', 'Board').objects.filter(has_glass=False).update(glass=0)


def set_options(apps, schema_editor):
    apps.get_model('boards', 'Board').objects.filter(glass__gt=0).update(has_glass=True)


class Migration(migrations.Migration):
    dependencies = [
        ('boards', '0012_unaccent'),
    ]

    operations = [
        migrations.AddField(
            model_name='board',
            name='glass',
            field=models.PositiveSmallIntegerField(
                default=50, validators=[django.core.validators.MaxValueValidator(100)], verbose_name='glass effect'),
        ),
        migrations.RunPython(set_levels, set_options),
        migrations.RemoveField(model_name='board', name='has_glass'),
    ]
