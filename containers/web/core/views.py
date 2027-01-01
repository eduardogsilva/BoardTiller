import json
from hashlib import sha256
from pathlib import Path

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib.staticfiles import finders
from django.contrib.staticfiles.storage import staticfiles_storage
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import get_language
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from core.updates import get_new_version, get_server_url

# Files the offline page needs. The others are cached the first time they are used.
OFFLINE_FILES = [
    'vendor/tabler-core/css/tabler.min.css', 'vendor/tabler-icons/tabler-icons.min.css', 'css/app.css',
    'vendor/tabler-core/js/tabler.min.js', 'vendor/htmx/htmx.min.js', 'vendor/idiomorph/idiomorph-ext.min.js',
    'vendor/sortablejs/Sortable.min.js', 'js/theme-init.js', 'js/app.js', 'img/icon.svg',
    'vendor/nunito/nunito-latin-wght-normal.woff2',
]


def manifest(request):
    icons = [
        {'src': static('img/icon-192.png'), 'sizes': '192x192', 'type': 'image/png'},
        {'src': static('img/icon-512.png'), 'sizes': '512x512', 'type': 'image/png'},
        {'src': static('img/icon-maskable-192.png'), 'sizes': '192x192', 'type': 'image/png', 'purpose': 'maskable'},
        {'src': static('img/icon-maskable-512.png'), 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'},
    ]
    return JsonResponse({
        'id': '/', 'name': settings.APP_NAME, 'short_name': settings.APP_NAME,
        'description': str(settings.APP_DESCRIPTION), 'lang': get_language(), 'start_url': '/', 'scope': '/',
        'display': 'standalone', 'background_color': '#f6f8fb', 'theme_color': '#0f766e', 'icons': icons,
    }, content_type='application/manifest+json')


def get_static_version():
    """Changes whenever a static file changes, so each release replaces the cache of the previous one."""
    if settings.DEV_MODE:
        parts = [str(finders.find(path)) for path in OFFLINE_FILES]
    else:
        parts = sorted(staticfiles_storage.hashed_files.values())
    return sha256('|'.join(parts).encode()).hexdigest()[:12]


@never_cache
def service_worker(request):
    configuration = {
        'version': get_static_version(), 'files': [static(path) for path in OFFLINE_FILES],
        'staticUrl': settings.STATIC_URL, 'isDevelopment': settings.DEV_MODE,
    }
    if settings.DEV_MODE:
        source = Path(finders.find('js/service-worker.js')).read_text()
    else:
        source = staticfiles_storage.open('js/service-worker.js').read().decode()
    return HttpResponse(
        f'const CONFIGURATION = {json.dumps(configuration)};\n{source}', content_type='text/javascript',
        headers={'Service-Worker-Allowed': '/'},
    )


def offline(request):
    return render(request, 'core/offline.html', {'page_title': _('Offline')})


@never_cache
def ping(request):
    """A light address that tells whether the server is reachable."""
    return HttpResponse(status=204)


@login_required
def updates(request):
    """The browser loads the release notes from the update server, so this page does not wait for it."""
    return render(request, 'core/updates.html', {
        'page_title': _('Updates'), 'version': settings.VERSION, 'new_version': get_new_version(),
        'notes_url': get_server_url('application_changelog'),
        'instructions_url': f'{settings.REPOSITORY_URL}#updating',
    })


@require_POST
def set_language(request):
    """Saves the language in the browser, for pages without sign-in. An empty choice returns to the detection."""
    next_url = request.POST.get('next', '')
    if not url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
        next_url = '/'
    response = redirect(next_url)
    language = request.POST.get('language', '')
    if language in dict(settings.LANGUAGES):
        response.set_cookie(
            settings.LANGUAGE_COOKIE_NAME, language, max_age=365 * 24 * 60 * 60, samesite='Lax',
            secure=settings.SESSION_COOKIE_SECURE)
    else:
        response.delete_cookie(settings.LANGUAGE_COOKIE_NAME)
    return response
