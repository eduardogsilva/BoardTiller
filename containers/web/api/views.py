from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.template.loader import render_to_string
from django.views.decorators.csrf import csrf_exempt


def render_guide(request, template):
    text = render_to_string(template, {
        'server_url': request.build_absolute_uri('/').rstrip('/'),
        'requests_limit': settings.API_REQUESTS_PER_MINUTE, 'changes_limit': settings.API_CHANGES_PER_MINUTE,
    })
    return HttpResponse(text, content_type='text/markdown; charset=utf-8')


def guide(request):
    """Instructions for AI assistants. Public, because it contains no data and the AI reads it before connecting."""
    return render_guide(request, 'api/guide.md')


def integration_guide(request):
    """Instructions for whoever develops a form or system that uses the API. Public, as the other guide."""
    return render_guide(request, 'api/integrations.md')


@csrf_exempt
def unknown_address(request, address):
    return JsonResponse({
        'code': 'unknown_address', 'message': 'This address does not exist. Read the guide at /api/v1/guide.md.',
        'fields': {}}, status=404)
