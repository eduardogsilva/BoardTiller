#!/bin/sh
set -e

python manage.py wait_for_database
python manage.py migrate --noinput

if [ "$DEV_MODE" = "true" ]; then
    echo "DEV_MODE is enabled: starting runserver. Do not use this in production."
    exec python manage.py runserver 0.0.0.0:8000
fi

exec gunicorn boardtiller.wsgi:application --bind 0.0.0.0:8000 --workers "${GUNICORN_WORKERS:-3}" --no-control-socket --access-logfile -
