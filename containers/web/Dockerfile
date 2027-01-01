FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system boardtiller \
    && useradd --system --gid boardtiller --home /app boardtiller \
    && install --directory --owner boardtiller --group boardtiller /attachments /app_secrets /database

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# The key is only used by this command.
RUN SECRET_KEY=collectstatic-only python manage.py collectstatic --noinput \
    && chmod +x entrypoint.sh

USER boardtiller

EXPOSE 8000

ENTRYPOINT ["/app/entrypoint.sh"]
