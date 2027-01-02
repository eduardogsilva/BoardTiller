from django.conf import settings

from notifications.push import get_public_key


def interface(request):
    is_dialog = getattr(request, 'is_dialog', False)
    return {
        'base_template': 'dialog.html' if is_dialog else 'base.html',
        'is_dialog': is_dialog,
        'refresh_seconds': settings.AUTO_REFRESH_SECONDS,
        'push_key': get_public_key(),
        'app_name': settings.APP_NAME,
        'emails_enabled': settings.EMAILS_ENABLED,
        'languages': settings.LANGUAGES,
        'chosen_language': request.COOKIES.get(settings.LANGUAGE_COOKIE_NAME, ''),
    }
