from hashlib import sha256
from urllib.parse import quote

from django.conf import settings
from django.db.models import Count, Max
from django.http import HttpResponse
from django.middleware.csrf import get_token
from django.shortcuts import render
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.html import format_html
from django.utils.translation import get_language


class AutoRefresh:
    """Keeps the main block of a page up to date. Pages whose view does not use it never refresh."""

    UPDATED = 'updated'
    CONTENT = 'content'

    def __init__(self, request, mode, every=None, querysets=()):
        if mode not in (self.UPDATED, self.CONTENT):
            raise ValueError(f'Unknown refresh mode: {mode}')
        if (mode == self.UPDATED) != bool(querysets):
            raise ValueError('The updated mode requires querysets, and the content mode does not use them.')
        self.request = request
        self.mode = mode
        self.every = every or settings.AUTO_REFRESH_SECONDS
        self.page_version = request.headers.get('X-Refresh-Version')
        self.checked_at = timezone.now()
        self.version = self.get_updated_version(querysets) if mode == self.UPDATED else None

    def get_updated_version(self, querysets):
        parts = [self.request.get_full_path(), get_language() or '', str(self.request.user.uuid)]
        for queryset in querysets:
            summary = queryset.order_by().aggregate(latest=Max('updated'), total=Count('uuid'))
            parts.append(f'{summary["latest"]}/{summary["total"]}')
        return self.get_hash('|'.join(parts))

    @staticmethod
    def get_hash(text):
        return sha256(text.encode()).hexdigest()[:16]

    @property
    def is_unchanged(self):
        return self.version is not None and self.page_version == self.version

    @property
    def page_updated_at(self):
        """When the page got the content it is showing."""
        return parse_datetime(self.request.headers.get('X-Refresh-Since', ''))

    def render(self, template, block_template, context, notice='', status=200):
        if self.is_unchanged:
            return HttpResponse(status=204)
        # The token differs on every request, so it is left out of the comparison.
        token = get_token(self.request)
        block = render_to_string(block_template, {**context, 'csrf_token': token}, self.request)
        if self.mode == self.CONTENT:
            self.version = self.get_hash(block.replace(token, ''))
            if self.is_unchanged:
                return HttpResponse(status=204)
        if self.page_version is None:
            return render(self.request, template, {**context, 'auto_refresh_block': format_html(
                '<div id="{}" class="refresh-block" data-refresh-url="{}" data-refresh-every="{}"'
                ' data-refresh-version="{}" data-refresh-since="{}">{}</div>',
                'dialog-refresh' if self.request.is_dialog else 'auto-refresh',
                self.request.get_full_path(), self.every, self.version, self.checked_at.isoformat(), block,
            )}, status=status)
        # Same address as the page: the browser must not keep the block as if it were the page.
        return HttpResponse(block, headers={
            'X-Refresh-Version': self.version, 'X-Refresh-Since': self.checked_at.isoformat(),
            'X-Refresh-Notice': quote(str(notice)), 'Cache-Control': 'no-store',
        })
