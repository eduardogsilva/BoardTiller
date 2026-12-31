import smtplib
import ssl
from hashlib import sha256

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Show the fingerprint of the certificate of the mail server in .env, without signing in.'

    def handle(self, *args, **options):
        if not settings.EMAIL_HOST:
            raise CommandError('Set EMAIL_HOST in .env and recreate the container first.')
        if settings.EMAIL_SECURITY == 'none':
            raise CommandError('With EMAIL_SECURITY=none, no certificate is used.')
        # Only reads the certificate. No password is sent through this connection.
        context = ssl._create_unverified_context()
        address = (settings.EMAIL_HOST, settings.EMAIL_PORT)
        try:
            if settings.EMAIL_USE_SSL:
                server = smtplib.SMTP_SSL(*address, timeout=settings.EMAIL_TIMEOUT, context=context)
            else:
                server = smtplib.SMTP(*address, timeout=settings.EMAIL_TIMEOUT)
                server.starttls(context=context)
            fingerprint = sha256(server.sock.getpeercert(binary_form=True)).digest().hex(':').upper()
            server.quit()
        except (OSError, smtplib.SMTPException) as error:
            raise CommandError(f'Could not read the certificate: {error}')
        self.stdout.write(f'Certificate of {settings.EMAIL_HOST}:{settings.EMAIL_PORT}\n\n')
        self.stdout.write(f'EMAIL_CERTIFICATE_SHA256={fingerprint}\n\n')
        self.stdout.write('Compare it with the certificate installed on the mail server before adding it to .env.')
