#!/bin/sh
set -e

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
