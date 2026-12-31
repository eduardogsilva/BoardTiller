#!/bin/bash
# Updates the translation files (locale/) from the code, compiles them and shows what is left to translate.
# Uses the .venv of this folder and requires gettext.
set -e
cd "$(dirname "$0")"

# One entry per language in LANGUAGES (settings.py), besides English.
LOCALES="pt_BR"

export SECRET_KEY=unused
for locale in $LOCALES; do
    .venv/bin/python manage.py makemessages -l "$locale" --no-obsolete --ignore='.venv/*' --ignore='staticfiles/*'
done
.venv/bin/python manage.py compilemessages --ignore='.venv/*'

for locale in $LOCALES; do
    echo -n "$locale: "
    msgfmt --statistics "locale/$locale/LC_MESSAGES/django.po" -o /dev/null 2>&1
done
