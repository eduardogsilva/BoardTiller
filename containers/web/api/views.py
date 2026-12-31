from django.conf import settings
from django.http import HttpResponse
from django.template.loader import render_to_string


def guide(request):
    """Instructions for AI assistants. Public, because it contains no data and the AI reads it before connecting."""
    text = render_to_string('api/guide.md', {
        'server_url': request.build_absolute_uri('/').rstrip('/'),
        'requests_limit': settings.API_REQUESTS_PER_MINUTE, 'changes_limit': settings.API_CHANGES_PER_MINUTE,
    })
    return HttpResponse(text, content_type='text/markdown; charset=utf-8')
