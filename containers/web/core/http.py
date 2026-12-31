import uuid

from django.http import Http404, HttpResponse
from django.shortcuts import redirect, resolve_url


def parse_uuid(value):
    """A uuid received as a plain parameter. Anything else is treated as an object that does not exist."""
    try:
        return uuid.UUID(str(value))
    except ValueError:
        raise Http404


def redirect_page(request, to, *args):
    """Redirects the whole page, even when the request came from a dialog."""
    if request.is_dialog:
        return HttpResponse(status=204, headers={'HX-Redirect': resolve_url(to, *args)})
    return redirect(to, *args)
