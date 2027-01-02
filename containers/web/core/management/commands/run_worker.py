import logging
import signal
import sys
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections, connection

from automations.engine import run_due, run_scheduled
from boards.scrum import save_sprint_days
from core.database import try_process_lock
from core.updates import check_updates
from integrations.notices import notify_expiring_keys
from integrations.requests import delete_old_logs
from integrations.webhooks import send_pending
from notifications.emails import send_summaries
from notifications.services import notify_due_cards

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 60
# Any fixed number, used only for this purpose in the database.
LOCK_NUMBER = 7236401
TASKS = [
    notify_due_cards, run_due, run_scheduled, save_sprint_days, send_summaries, check_updates, notify_expiring_keys,
    send_pending, delete_old_logs]


class Command(BaseCommand):
    help = 'Run the periodic tasks: due dates, scheduled automations, sprint charts, email summaries, update check and webhooks.'

    def add_arguments(self, parser):
        parser.add_argument('--once', action='store_true', help='Run each task once and exit.')

    def handle(self, *args, **options):
        # As the main process of a container, it has to handle the request to stop.
        signal.signal(signal.SIGTERM, lambda number, frame: sys.exit(0))
        while True:
            self.run_tasks()
            if options['once']:
                return
            time.sleep(INTERVAL_SECONDS)

    def run_tasks(self):
        """A failure in one task does not stop the others. The lock avoids two processes doing the same work."""
        close_old_connections()
        try:
            with try_process_lock(LOCK_NUMBER) as is_locked:
                if is_locked:
                    for task in TASKS:
                        self.run_task(task)
        except Exception:
            logger.exception('The database is not available.')
            connection.close()

    def run_task(self, task):
        try:
            task()
        except Exception:
            logger.exception('The task %s failed.', task.__name__)
