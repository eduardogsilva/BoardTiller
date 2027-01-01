import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Write a copy of the SQLite database to the standard output. The application can stay in use.'

    def handle(self, *args, **options):
        if settings.DATABASE_ENGINE != 'sqlite':
            raise CommandError('This installation uses PostgreSQL. Use pg_dump instead.')
        if sys.stdout.isatty():
            raise CommandError('Send the output to a file.')
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'copy.sqlite3'
            with closing(sqlite3.connect(settings.SQLITE_PATH, timeout=20)) as source, \
                    closing(sqlite3.connect(path)) as copy:
                source.backup(copy)
            with open(path, 'rb') as file:
                shutil.copyfileobj(file, sys.stdout.buffer)
