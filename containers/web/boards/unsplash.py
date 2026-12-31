"""Client of the Unsplash API, the source of photo backgrounds. The rules of the service are in
https://help.unsplash.com/en/articles/2511245-unsplash-api-guidelines"""

import json
import logging
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.utils.translation import gettext as _

API_URL = 'https://api.unsplash.com'
IMAGE_URL = 'https://images.unsplash.com/'
WEBSITE_URL = 'https://unsplash.com'
TIMEOUT_SECONDS = 5
PAGE_SIZE = 24

logger = logging.getLogger(__name__)


class UnsplashError(Exception):
    """The message can be displayed to people."""


def is_enabled():
    return bool(settings.UNSPLASH_ACCESS_KEY)


def request_json(url):
    request = Request(url, headers={
        'Authorization': f'Client-ID {settings.UNSPLASH_ACCESS_KEY}', 'Accept-Version': 'v1'})
    try:
        with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return json.load(response)
    except HTTPError as error:
        logger.warning('Unsplash answered with status %s', error.code)
        if error.code == 429 or error.headers.get('X-Ratelimit-Remaining') == '0':
            raise UnsplashError(_('The hourly limit of photo searches was reached. Try again later.')) from error
        raise UnsplashError(_('Photos are unavailable. Try again later.')) from error
    except (OSError, HTTPException, ValueError) as error:
        logger.warning('Unsplash request failed: %s', error)
        raise UnsplashError(_('Photos are unavailable. Try again later.')) from error


def add_referral(url):
    """Links to Unsplash must identify the application."""
    return f'{url}?{urlencode({"utm_source": settings.APP_NAME.lower(), "utm_medium": "referral"})}'


def get_website_url():
    return add_referral(f'{WEBSITE_URL}/')


def read_photo(photo):
    return {
        'id': photo['id'],
        'image_url': photo['urls']['raw'],
        'thumbnail_url': photo['urls']['small'],
        'description': photo.get('alt_description') or '',
        'photographer_name': photo['user']['name'],
        'photographer_url': add_referral(photo['user']['links']['html']),
        'download_url': photo['links']['download_location'],
    }


def is_free(photo):
    """Photos of the paid plan are served from another address."""
    return photo['urls']['raw'].startswith(IMAGE_URL)


def list_photos(search='', page=1):
    """One page of photos, and whether there are more."""
    parameters = {'orientation': 'landscape', 'per_page': PAGE_SIZE, 'page': page}
    if search:
        found = request_json(f'{API_URL}/search/photos?' + urlencode(
            {**parameters, 'query': search, 'content_filter': 'high'}))
        photos, has_more = found['results'], page < found['total_pages']
    else:
        photos = request_json(f'{API_URL}/topics/wallpapers/photos?' + urlencode(parameters))
        has_more = len(photos) == PAGE_SIZE
    return [read_photo(photo) for photo in photos if is_free(photo)], has_more


def get_photo(photo_id):
    photo = request_json(f'{API_URL}/photos/{photo_id}')
    if not is_free(photo):
        raise UnsplashError(_('This photo is not available.'))
    return read_photo(photo)


def track_selection(photo):
    """Unsplash requires this request when a photo is chosen. A failure does not undo the choice."""
    if photo['download_url'].startswith(f'{API_URL}/'):
        try:
            request_json(photo['download_url'])
        except UnsplashError:
            pass
