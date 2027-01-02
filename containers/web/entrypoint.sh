#!/bin/sh
set -e

SECRET_KEY_FILE=/app_secrets/secret_key
PUSH_KEY_FILE=/app_secrets/push_key.pem

if [ "$POSTGRES_PASSWORD" = "change-me" ]; then
    echo "POSTGRES_PASSWORD still has the example value. Choose a password in .env and start the containers again."
    exit 1
fi

if [ -z "$SECRET_KEY" ]; then
    if [ "$1" = "worker" ]; then
        until [ -s "$SECRET_KEY_FILE" ]; do sleep 2; done
    elif [ ! -s "$SECRET_KEY_FILE" ]; then
        # Kept in a volume, so that people stay signed in when the container is replaced.
        (umask 077 && python -c "import secrets; print(secrets.token_urlsafe(64))" > "$SECRET_KEY_FILE.new")
        mv "$SECRET_KEY_FILE.new" "$SECRET_KEY_FILE"
        echo "SECRET_KEY created."
    fi
fi

if [ "$1" != "worker" ] && [ ! -s "$PUSH_KEY_FILE" ]; then
    # Identifies this installation to the push services of the browsers.
    (umask 077 && python -c "
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
key = ec.generate_private_key(ec.SECP256R1())
print(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode(), end='')
" > "$PUSH_KEY_FILE.new")
    mv "$PUSH_KEY_FILE.new" "$PUSH_KEY_FILE"
    echo "Key for push notifications created."
fi

python manage.py wait_for_database

if [ "$1" = "worker" ]; then
    # The web container applies the migrations.
    until python manage.py migrate --check > /dev/null 2>&1; do sleep 3; done
    exec python manage.py run_worker
fi

python manage.py migrate --noinput

if [ "$DEV_MODE" = "true" ]; then
    echo "DEV_MODE is enabled: starting runserver. Do not use this in production."
    exec python manage.py runserver 0.0.0.0:8000
fi

exec gunicorn boardtiller.wsgi:application --bind 0.0.0.0:8000 --workers "${GUNICORN_WORKERS:-3}" --threads 4 --no-control-socket --access-logfile -
