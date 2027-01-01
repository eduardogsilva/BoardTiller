from django.contrib.postgres.operations import UnaccentExtension
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('boards', '0011_timeline_position'),
    ]

    operations = [
        UnaccentExtension(),
    ]
