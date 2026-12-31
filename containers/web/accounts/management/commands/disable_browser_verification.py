from django.core.management.base import BaseCommand

from accounts import challenge

ABOUT = """\
It should not normally be disabled:

How it works
  Before a form is sent, the browser solves a small calculation, usually in about a second. People barely notice it, but
  bots that try thousands of passwords have to solve a new one for every attempt.

Privacy
  Everything runs in the browser and on this server. Nothing is sent to other services, and there is no tracking.

If it fails
  Open the verification details below the button of the sign-in page and click "Copy details".
"""


class Command(BaseCommand):
    help = 'Disable the browser verification of the sign-in and sign-up forms until the container restarts.'

    def add_arguments(self, parser):
        parser.add_argument('--enable', action='store_true', help='Enable it again without restarting the container.')

    def handle(self, *args, **options):
        if options['enable']:
            challenge.DISABLED_FILE.unlink(missing_ok=True)
            self.stdout.write(self.style.SUCCESS('Browser verification is enabled.'))
            return
        challenge.DISABLED_FILE.touch()
        self.stdout.write(self.style.WARNING('Browser verification is disabled until the container restarts.'))
        self.stdout.write('Passwords are still required. Reload the sign-in page before signing in.\n\n')
        self.stdout.write(ABOUT)
        self.stdout.write('\nTo enable it now: python manage.py disable_browser_verification --enable')
