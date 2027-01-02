import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from django.utils.translation import gettext_lazy as _

BASE_DIR = Path(__file__).resolve().parent.parent

# Set only in the compose files. Without it, the application runs as production.
DEV_MODE = os.environ.get('DEV_MODE', '').lower() == 'true'
DEBUG = DEV_MODE

# Created by entrypoint.sh in the first start, in a volume. A key in the environment takes precedence.
SECRET_KEY_FILE = Path('/app_secrets/secret_key')
SECRET_KEY = os.environ.get('SECRET_KEY', '')
if not SECRET_KEY and SECRET_KEY_FILE.is_file():
    SECRET_KEY = SECRET_KEY_FILE.read_text().strip()
if not SECRET_KEY:
    raise ImproperlyConfigured('There is no SECRET_KEY. The container creates one in the first start.')
# Identifies this installation to the push services. Created by entrypoint.sh in the first start, in the same volume.
PUSH_KEY_FILE = Path('/app_secrets/push_key.pem')
# The public address, without https://. Production is always behind a reverse proxy with HTTPS.
SITE_HOST = os.environ.get('SITE_HOST', '').strip()
if '/' in SITE_HOST or ',' in SITE_HOST:
    raise ImproperlyConfigured('SITE_HOST must be a single host name, without https://. Example: boards.example.com')
if DEV_MODE:
    ALLOWED_HOSTS = ['localhost', '127.0.0.1']
    TRUSTED_PROXY_COUNT = 0
else:
    ALLOWED_HOSTS = [SITE_HOST.partition(':')[0]]
    CSRF_TRUSTED_ORIGINS = [f'https://{SITE_HOST}']
    TRUSTED_PROXY_COUNT = int(os.environ.get('TRUSTED_PROXY_COUNT') or 1)
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
# For links created outside a request.
SITE_URL = f'https://{SITE_HOST}' if SITE_HOST and not DEV_MODE else 'http://localhost:8000'
SESSION_COOKIE_SECURE = not DEV_MODE
# Counted from the last use: accounts/sessions.py renews it.
SESSION_COOKIE_AGE = 30 * 24 * 60 * 60
CSRF_COOKIE_SECURE = not DEV_MODE
X_FRAME_OPTIONS = 'DENY'

INSTALLED_APPS = [
    'core',
    'accounts',
    'tenancy',
    'activity',
    'assistants',
    'integrations',
    'boards',
    'api',
    'mcp',
    'notifications',
    'automations',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.postgres',
    'django.contrib.staticfiles',
    'crispy_forms',
    'crispy_bootstrap5',
]

if DEV_MODE:
    # WhiteNoise also serves the static files of runserver, so the browser checks for changes on every load.
    INSTALLED_APPS.insert(0, 'whitenoise.runserver_nostatic')

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.locale.LocaleMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'accounts.sessions.SessionActivityMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'core.middleware.UserPreferencesMiddleware',
    'core.middleware.HtmxMiddleware',
    'integrations.middleware.RequestLogMiddleware',
]

ROOT_URLCONF = 'boardtiller.urls'
WSGI_APPLICATION = 'boardtiller.wsgi.application'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'core.context_processors.interface',
            ],
        },
    },
]

# Set only in the compose files, like DEV_MODE.
DATABASE_ENGINE = os.environ.get('DATABASE_ENGINE') or 'postgresql'
SQLITE_PATH = Path(os.environ.get('SQLITE_PATH') or '/database/boardtiller.sqlite3')
if DATABASE_ENGINE == 'postgresql':
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': os.environ.get('POSTGRES_DB', 'boardtiller'),
            'USER': os.environ.get('POSTGRES_USER', 'boardtiller'),
            'PASSWORD': os.environ.get('POSTGRES_PASSWORD', ''),
            'HOST': os.environ.get('POSTGRES_HOST', 'db'),
            'PORT': os.environ.get('POSTGRES_PORT', '5432'),
            'CONN_MAX_AGE': 0 if DEV_MODE else 60,
        },
    }
elif DATABASE_ENGINE == 'sqlite':
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': SQLITE_PATH,
            'CONN_MAX_AGE': 0 if DEV_MODE else 60,
            'OPTIONS': {
                # Seconds that a change waits for the previous one.
                'timeout': 20,
                # Transactions that change data run one at a time. The services depend on it, see core/database.py.
                'transaction_mode': 'IMMEDIATE',
                # Pages can be read during a change.
                'init_command': 'PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;',
            },
        },
    }
    # SQLite has no constraint that treats empty values as equal. The services check these rules in the transaction.
    SILENCED_SYSTEM_CHECKS = ['models.W047']
else:
    raise ImproperlyConfigured('DATABASE_ENGINE must be postgresql or sqlite.')
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

AUTH_USER_MODEL = 'accounts.User'
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]
LOGIN_URL = 'login'
LOGIN_REDIRECT_URL = 'home'
LOGOUT_REDIRECT_URL = 'login'

LANGUAGE_CODE = 'en'
LANGUAGES = [
    ('en', 'English'),
    ('pt-br', 'Português'),
]
LOCALE_PATHS = [BASE_DIR / 'locale']
TIME_ZONE = os.environ.get('TZ') or 'America/Sao_Paulo'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [BASE_DIR / 'static']
# Icons that browsers look for at the root of the site, such as /apple-touch-icon.png.
WHITENOISE_ROOT = BASE_DIR / 'root_files'
# Outside the public files. In the containers, it is a volume.
ATTACHMENTS_ROOT = Path(os.environ.get('ATTACHMENTS_ROOT') or '/attachments')
ATTACHMENT_MAX_BYTES = int(os.environ.get('ATTACHMENT_MAX_MB') or 25) * 1024 ** 2
# Zero removes the limit.
ATTACHMENTS_ACCOUNT_BYTES = int(float(os.environ.get('ATTACHMENTS_ACCOUNT_GB') or 2) * 1024 ** 3)
FILE_UPLOAD_HANDLERS = [
    'core.uploads.SizeLimitHandler',
    'django.core.files.uploadhandler.MemoryFileUploadHandler',
    'django.core.files.uploadhandler.TemporaryFileUploadHandler',
]

STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {
        'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage' if DEV_MODE
        else 'whitenoise.storage.CompressedManifestStaticFilesStorage',
    },
}

CRISPY_ALLOWED_TEMPLATE_PACKS = 'bootstrap5'
CRISPY_TEMPLATE_PACK = 'bootstrap5'

AUTO_REFRESH_SECONDS = int(os.environ.get('AUTO_REFRESH_SECONDS') or 30)
# Without a key, boards have no photo backgrounds.
UNSPLASH_ACCESS_KEY = os.environ.get('UNSPLASH_ACCESS_KEY', '')

SIGN_UP_MODE = os.environ.get('SIGN_UP_MODE') or 'invite_only'
if SIGN_UP_MODE not in ('open', 'invite_only'):
    raise ImproperlyConfigured('SIGN_UP_MODE must be open or invite_only.')

# For each IP address. Zero disables the limit.
SIGN_IN_ATTEMPTS_PER_MINUTE = int(os.environ.get('SIGN_IN_ATTEMPTS_PER_MINUTE') or 5)
SIGN_IN_ATTEMPTS_PER_HOUR = int(os.environ.get('SIGN_IN_ATTEMPTS_PER_HOUR') or 20)

# For each assistant, and for each address that sends invalid keys. Zero disables the limit.
API_REQUESTS_PER_MINUTE = int(os.environ.get('API_REQUESTS_PER_MINUTE') or 120)
API_CHANGES_PER_MINUTE = int(os.environ.get('API_CHANGES_PER_MINUTE') or 30)
API_INVALID_KEYS_PER_MINUTE = int(os.environ.get('API_INVALID_KEYS_PER_MINUTE') or 20)

EMAIL_HOST = os.environ.get('EMAIL_HOST', '')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT') or 587)
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '')
EMAIL_SECURITY = os.environ.get('EMAIL_SECURITY') or 'starttls'
if EMAIL_SECURITY not in ('starttls', 'ssl', 'none'):
    raise ImproperlyConfigured('EMAIL_SECURITY must be starttls, ssl or none.')
EMAIL_USE_TLS = EMAIL_SECURITY == 'starttls'
EMAIL_USE_SSL = EMAIL_SECURITY == 'ssl'
EMAIL_TIMEOUT = 10
EMAIL_BACKEND = 'core.mail.EmailBackend'
# Accepts a self-signed certificate, but only the one with this fingerprint.
EMAIL_CERTIFICATE_SHA256 = os.environ.get('EMAIL_CERTIFICATE_SHA256', '').replace(':', '').strip().lower()
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', '')
# Without a server and a sender, nobody can create an account or recover a password.
EMAILS_ENABLED = bool(EMAIL_HOST and DEFAULT_FROM_EMAIL)
# Hours that unread notifications wait, to be sent together. Zero disables the activity emails.
NOTIFICATION_EMAIL_HOURS = int(os.environ.get('NOTIFICATION_EMAIL_HOURS') or 6)
EMAIL_2FA_ENABLED = os.environ.get('EMAIL_2FA_ENABLED', '').lower() == 'true'
if EMAIL_2FA_ENABLED and not EMAILS_ENABLED:
    raise ImproperlyConfigured('EMAIL_2FA_ENABLED requires EMAIL_HOST and DEFAULT_FROM_EMAIL.')
EMAIL_VERIFICATION_TIMEOUT = 24 * 60 * 60
PASSWORD_RESET_TIMEOUT = 60 * 60

APP_NAME = 'BoardTiller'
# Changes with each release. The update check compares it with the newest one.
VERSION = '0.0011'
REPOSITORY_URL = 'https://github.com/eduardogsilva/BoardTiller'
APP_DESCRIPTION = _('Boards for people and AI assistants')
