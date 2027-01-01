from django.db import migrations, models


def copy_uuids(apps, schema_editor):
    for saved in apps.get_model('api', 'IdempotentRequest').objects.exclude(object_uuid=None):
        saved.object_uuids = [str(saved.object_uuid)]
        saved.save()


class Migration(migrations.Migration):
    dependencies = [('api', '0004_api_usage')]

    operations = [
        migrations.AddField('idempotentrequest', 'object_uuids', models.JSONField(default=list)),
        migrations.RunPython(copy_uuids, migrations.RunPython.noop),
        migrations.RemoveField('idempotentrequest', 'object_uuid'),
    ]
