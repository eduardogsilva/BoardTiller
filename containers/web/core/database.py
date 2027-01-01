"""What differs between PostgreSQL and SQLite.

With SQLite, every transaction reserves the database when it starts (see DATABASES in the settings), so they run one at a
time. This replaces select_for_update(), which SQLite ignores.
"""

import fcntl
from contextlib import contextmanager
from pathlib import Path
from unicodedata import combining, normalize

from django.conf import settings
from django.db import connection


def remove_accents(text):
    if text is None:
        return None
    return ''.join(character for character in normalize('NFKD', str(text)) if not combining(character)).casefold()


def add_sqlite_functions(connection, **kwargs):
    """The searches use the unaccent extension of PostgreSQL. SQLite receives a function with the same name."""
    if connection.vendor == 'sqlite':
        connection.connection.create_function('UNACCENT', 1, remove_accents, deterministic=True)


def lock_transaction(number):
    """Waits for the other transactions with the same number. Call it in a transaction."""
    if connection.vendor == 'postgresql':
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_xact_lock(%s)', [number])


@contextmanager
def try_process_lock(number):
    """Returns whether this process got the lock. It is released at the end, even if the process is interrupted."""
    if connection.vendor == 'sqlite':
        with open(Path(settings.SQLITE_PATH).with_name(f'process-{number}.lock'), 'w') as file:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
            else:
                yield True
        return
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_try_advisory_lock(%s)', [number])
        is_locked = cursor.fetchone()[0]
    try:
        yield is_locked
    finally:
        if is_locked:
            try:
                with connection.cursor() as cursor:
                    cursor.execute('SELECT pg_advisory_unlock(%s)', [number])
            except Exception:
                # Closing the connection also releases the lock.
                connection.close()
