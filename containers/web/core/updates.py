"""Notice of a new version. The worker asks the update server, and the pages only read the stored answer."""

import json
import logging
import re
from datetime import timedelta
from decimal import Decimal
from http.client import HTTPException
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.utils import timezone

from core.models import UpdateCheck

SERVER_URL = 'https://updates.eth0.com.br/api'
TIMEOUT_SECONDS = 10
CHECK_INTERVAL = timedelta(hours=1)
RETRY_INTERVAL = timedelta(minutes=15)
VERSION_PATTERN = re.compile(r'[0-9]{1,6}(\.[0-9]{1,6})?')

logger = logging.getLogger(__name__)


def get_server_url(name):
    return f'{SERVER_URL}/{name}/?{urlencode({"app": settings.APP_NAME.lower(), "version": settings.VERSION})}'


def request_latest_version():
    """The newest version, or an empty text if the installed one is up to date."""
    # The server refuses the default identification of Python.
    request = Request(
        get_server_url('check_updates'), headers={'User-Agent': f'{settings.APP_NAME}/{settings.VERSION}'})
    with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        answer = json.load(response)
    if not answer['update_available']:
        return ''
    version = str(answer['current_version'])
    if not VERSION_PATTERN.fullmatch(version):
        raise ValueError('The update server sent an invalid version.')
    return version


def check_updates():
    now = timezone.now()
    check = UpdateCheck.objects.first() or UpdateCheck()
    if check.next_check and check.next_check > now:
        return
    try:
        check.latest_version = request_latest_version()
        check.next_check = now + CHECK_INTERVAL
    except (OSError, HTTPException, ValueError, KeyError, TypeError) as error:
        logger.warning('The update check failed: %s', error)
        check.latest_version = ''
        check.next_check = now + RETRY_INTERVAL
    check.save()


def get_new_version():
    """Compared with the installed version, so the notice disappears as soon as the application is updated."""
    version = UpdateCheck.objects.values_list('latest_version', flat=True).first()
    return version if version and Decimal(version) > Decimal(settings.VERSION) else ''
