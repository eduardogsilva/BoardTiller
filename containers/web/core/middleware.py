import zoneinfo

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import resolve_url
from django.utils import timezone, translation
from django.utils.translation.trans_real import get_supported_language_variant, parse_accept_lang_header


def detect_language(request):
    """The preferred browser language among those of the project, ignoring any saved choice."""
    for code, priority in parse_accept_lang_header(request.headers.get('Accept-Language', '')):
        if code == '*':
            break
        try:
            return get_supported_language_variant(code)
        except LookupError:
            continue
    return settings.LANGUAGE_CODE


class UserPreferencesMiddleware:
    """Applies the language and the time zone saved in the account. Runs after the authentication."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = request.user
        if user.is_authenticated:
            language = user.language or detect_language(request)
            translation.activate(language)
            request.LANGUAGE_CODE = translation.get_language()
        if user.is_authenticated and user.timezone:
            with timezone.override(zoneinfo.ZoneInfo(user.timezone)):
                return self.get_response(request)
        return self.get_response(request)


class HtmxMiddleware:
    """Marks requests made from a dialog, and sends the whole page to the sign-in form when the session expires."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.is_dialog = request.headers.get('X-Dialog') == 'true'
        response = self.get_response(request)
        is_partial = request.headers.get('HX-Request') == 'true' or request.is_dialog
        if is_partial and response.status_code == 302 and response['Location'].startswith(
                resolve_url(settings.LOGIN_URL) + '?'):
            return HttpResponse(status=204, headers={'HX-Redirect': resolve_url(settings.LOGIN_URL)})
        if request.is_dialog:
            response['Cache-Control'] = 'no-store'
        return response
