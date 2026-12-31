import ssl
from hashlib import sha256

from django.conf import settings
from django.core.mail.backends import smtp
from django.utils.functional import cached_property


class PinnedContext(ssl.SSLContext):
    """Accepts only the certificate with the fingerprint in the settings, checked before the password is sent."""

    def wrap_socket(self, *args, **kwargs):
        connection = super().wrap_socket(*args, **kwargs)
        if sha256(connection.getpeercert(binary_form=True)).hexdigest() != settings.EMAIL_CERTIFICATE_SHA256:
            connection.close()
            raise ssl.SSLCertVerificationError('The certificate does not match EMAIL_CERTIFICATE_SHA256.')
        return connection


class EmailBackend(smtp.EmailBackend):
    @cached_property
    def ssl_context(self):
        if not settings.EMAIL_CERTIFICATE_SHA256:
            return super().ssl_context
        context = PinnedContext(ssl.PROTOCOL_TLS_CLIENT)
        # The fingerprint replaces the certificate authorities and the host name.
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context
