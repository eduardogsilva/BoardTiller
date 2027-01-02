"""Active sessions of a person, displayed in the account page."""

import re
from datetime import datetime, timedelta

from django.contrib.sessions.models import Session
from django.db import IntegrityError
from django.utils import timezone

from accounts.models import UserSession
from core.actor import get_client_ip

SIGNED_IN_KEY = 'signed_in_at'
# How often the last activity is saved.
ACTIVITY_INTERVAL = timedelta(minutes=1)
# How often the session of a person who uses the application is renewed.
RENEWAL_INTERVAL = timedelta(days=1)
RENEWED_KEY = 'renewed_at'


# The first one found is used, because browsers also include the names of the others.
BROWSERS = [
    (r'Edg(?:e|A|iOS)?/', 'Edge'), (r'OPR/', 'Opera'), (r'SamsungBrowser/', 'Samsung Internet'),
    (r'Firefox/|FxiOS/', 'Firefox'), (r'Chrome/|CriOS/', 'Chrome'), (r'Version/.*Safari/', 'Safari'),
]
SYSTEMS = [
    (r'iPhone', 'iPhone'), (r'iPad', 'iPad'), (r'Android', 'Android'), (r'Windows', 'Windows'),
    (r'Macintosh|Mac OS X', 'macOS'), (r'CrOS', 'ChromeOS'), (r'Linux', 'Linux'),
]


def describe_browser(user_agent):
    """Such as "Chrome, Windows". Empty when the browser does not identify itself."""
    return ', '.join(
        next((name for pattern, name in names if re.search(pattern, user_agent)), '')
        for names in (BROWSERS, SYSTEMS)).strip(', ')


def track_session(request):
    """Saves the address and the last activity. The automatic refresh of an open page is not an activity."""
    now = timezone.now()
    if SIGNED_IN_KEY not in request.session:
        request.session[SIGNED_IN_KEY] = now.isoformat()
    found = UserSession.objects.filter(session=request.session.session_key).first()
    address = get_client_ip(request)
    browser = describe_browser(request.headers.get('User-Agent', ''))
    if found is None:
        # The key of a session changes when the password does, but not when the person signed in.
        found = UserSession(
            session_id=request.session.session_key, user=request.user,
            signed_in_at=datetime.fromisoformat(request.session[SIGNED_IN_KEY]))
    elif 'X-Refresh-Version' in request.headers or (
            found.ip_address == address and found.browser == browser
            and found.last_activity > now - ACTIVITY_INTERVAL):
        return
    renewed_at = datetime.fromisoformat(
        request.session.get(RENEWED_KEY) or request.session[SIGNED_IN_KEY])
    if renewed_at < now - RENEWAL_INTERVAL:
        # Saving the session also starts its duration again.
        request.session[RENEWED_KEY] = now.isoformat()
    found.ip_address = address or None
    found.browser = browser
    found.last_activity = now
    try:
        found.save()
    except IntegrityError:
        # Another request of the same page saved it first, or the session has just ended.
        pass


class SessionActivityMiddleware:
    """Runs after the authentication."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            track_session(request)
        return self.get_response(request)


def get_active_sessions(user):
    return UserSession.objects.filter(user=user, session__expire_date__gt=timezone.now())


def end_session(user, uuid, current_key):
    """Ends one of the other sessions of a person. Returns whether it was found."""
    return bool(Session.objects.filter(user_session__user=user, user_session__uuid=uuid).exclude(
        session_key=current_key).delete()[0])


def end_other_sessions(user, session_key=''):
    """A new password already invalidates them. Deleting them also removes them from the list."""
    Session.objects.filter(user_session__user=user).exclude(session_key=session_key).delete()
