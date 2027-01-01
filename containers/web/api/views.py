from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.template.loader import render_to_string
from django.views.decorators.csrf import csrf_exempt


def guide(request):
    """Instructions for AI assistants. Public, because it contains no data and the AI reads it before connecting."""
    text = render_to_string('api/guide.md', {
        'server_url': request.build_absolute_uri('/').rstrip('/'),
        'requests_limit': settings.API_REQUESTS_PER_MINUTE, 'changes_limit': settings.API_CHANGES_PER_MINUTE,
    })
    return HttpResponse(text, content_type='text/markdown; charset=utf-8')


@csrf_exempt
def unknown_address(request, address):
    return JsonResponse({
        'code': 'unknown_address', 'message': 'This address does not exist. Read the guide at /api/v1/guide.md.',
        'fields': {}}, status=404)
