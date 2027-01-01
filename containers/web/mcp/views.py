import json
from urllib.parse import urlencode, urlsplit

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, HttpResponseNotAllowed, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from api.limits import LimitError, check_registration
from assistants.models import Assistant
from core.actor import Actor, get_client_ip
from mcp import services
from mcp.auth import authenticate
from mcp.clients import ClientError, accepts_redirect_uri, find_client, register_client
from mcp.forms import ConnectionForm
from mcp.models import Connection
from mcp.protocol import ProtocolError, answer

PARSE_ERROR = -32700


def get_site_url(request):
    return request.build_absolute_uri('/').rstrip('/')


def get_server_url(request):
    return request.build_absolute_uri(reverse('mcp'))


# Protocol

def error_response(status, code, message, message_id=None, data=None):
    error = {'code': code, 'message': message}
    if data:
        error['data'] = data
    content = {'jsonrpc': '2.0', 'error': error}
    if message_id is not None:
        content['id'] = message_id
    return JsonResponse(content, status=status)


def limit_response(error):
    response = error_response(429, 429, str(error))
    response['Retry-After'] = error.seconds
    return response


@csrf_exempt
def mcp(request):
    """The address that AI applications use. It accepts only tokens, never the session of the browser."""
    origin = request.headers.get('Origin')
    if origin and origin != get_site_url(request):
        return error_response(403, 403, 'Requests from web pages of other sites are not accepted.')
    try:
        if not authenticate(request):
            response = error_response(401, 401, 'The access token or API key is missing, invalid, expired or revoked.')
            metadata_url = request.build_absolute_uri(reverse('mcp_resource'))
            detail = ', error="invalid_token"' if 'Authorization' in request.headers else ''
            response['WWW-Authenticate'] = f'Bearer resource_metadata="{metadata_url}"{detail}'
            return response
    except LimitError as error:
        return limit_response(error)
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    try:
        message = json.loads(request.body)
    except ValueError:
        return error_response(400, PARSE_ERROR, 'The content is not valid JSON.')
    message_id = message.get('id') if isinstance(message, dict) else None
    try:
        result = answer(request, message)
    except ProtocolError as error:
        return error_response(error.status, error.code, error.message, message_id, error.data)
    except LimitError as error:
        return limit_response(error)
    if result is None:
        return HttpResponse(status=202)
    return JsonResponse({'jsonrpc': '2.0', 'id': message_id, 'result': result})


# Authorization

@require_GET
def resource_metadata(request):
    return JsonResponse({
        'resource': get_server_url(request), 'authorization_servers': [get_site_url(request)],
        'bearer_methods_supported': ['header'], 'resource_name': 'BoardTiller',
    })


@require_GET
def authorization_metadata(request):
    return JsonResponse({
        'issuer': get_site_url(request),
        'authorization_endpoint': request.build_absolute_uri(reverse('mcp_authorize')),
        'token_endpoint': request.build_absolute_uri(reverse('mcp_token')),
        'registration_endpoint': request.build_absolute_uri(reverse('mcp_register')),
        'response_types_supported': ['code'],
        'grant_types_supported': ['authorization_code', 'refresh_token'],
        'code_challenge_methods_supported': ['S256'],
        'token_endpoint_auth_methods_supported': ['none'],
        'client_id_metadata_document_supported': True,
        'authorization_response_iss_parameter_supported': True,
    })


@csrf_exempt
@require_POST
def register(request):
    try:
        check_registration(get_client_ip(request))
        client = register_client(json.loads(request.body))
    except LimitError as error:
        return limit_response(error)
    except ValueError:
        return JsonResponse({'error': 'invalid_client_metadata'}, status=400)
    except ClientError as error:
        return JsonResponse({'error': 'invalid_client_metadata', 'error_description': str(error)}, status=400)
    return JsonResponse({
        'client_id': client.client_id, 'client_id_issued_at': int(client.created.timestamp()),
        'client_name': client.name, 'redirect_uris': client.redirect_uris, 'token_endpoint_auth_method': 'none',
        'grant_types': ['authorization_code', 'refresh_token'], 'response_types': ['code'],
    }, status=201, headers={'Cache-Control': 'no-store'})


@csrf_exempt
@require_POST
def token(request):
    values = request.POST
    grant_type = values.get('grant_type')
    resource = values.get('resource')
    headers = {'Cache-Control': 'no-store'}
    if resource and resource.rstrip('/') != get_server_url(request):
        return JsonResponse({'error': 'invalid_target'}, status=400, headers=headers)
    try:
        if grant_type == 'authorization_code':
            tokens = services.exchange_code(
                values.get('client_id', ''), values.get('code', ''), values.get('redirect_uri', ''),
                values.get('code_verifier', ''))
        elif grant_type == 'refresh_token':
            tokens = services.refresh_connection(values.get('client_id', ''), values.get('refresh_token', ''))
        else:
            return JsonResponse({'error': 'unsupported_grant_type'}, status=400, headers=headers)
    except services.GrantError:
        return JsonResponse({'error': 'invalid_grant'}, status=400, headers=headers)
    return JsonResponse(tokens, headers=headers)


def return_to_client(request, **values):
    """Sends the browser back to the application, which may be a program with an address scheme of its own."""
    uri = request.GET['redirect_uri']
    values['iss'] = get_site_url(request)
    if 'state' in request.GET:
        values['state'] = request.GET['state']
    separator = '&' if urlsplit(uri).query else '?'
    return HttpResponse(status=302, headers={'Location': f'{uri}{separator}{urlencode(values)}'})


@never_cache
@login_required
def authorize(request):
    """The page where a person selects the assistant that an application will act as."""
    try:
        client = find_client(request.GET.get('client_id', ''))
        if not accepts_redirect_uri(client, request.GET.get('redirect_uri', '')):
            raise ClientError('The return address is not registered by the application.')
    except ClientError as error:
        # Without a known return address, the error is displayed here.
        return render(request, 'mcp/refused.html', {
            'page_title': _('Connection refused'), 'detail': str(error)}, status=400)
    challenge = request.GET.get('code_challenge', '')
    resource = request.GET.get('resource')
    if request.GET.get('response_type') != 'code':
        return return_to_client(request, error='unsupported_response_type')
    if not 43 <= len(challenge) <= 128 or request.GET.get('code_challenge_method') != 'S256':
        return return_to_client(request, error='invalid_request', error_description='PKCE with S256 is required.')
    if resource and resource.rstrip('/') != get_server_url(request):
        return return_to_client(request, error='invalid_target')
    if request.method == 'POST' and 'cancel' in request.POST:
        return return_to_client(request, error='access_denied')
    assistants = Assistant.objects.editable_by(request.user).select_related('user')
    form = ConnectionForm(assistants, request.POST or None)
    if form.is_valid():
        code = services.authorize_connection(
            Actor.from_request(request), client, form.cleaned_data['assistant'], request.GET['redirect_uri'], challenge)
        return return_to_client(request, code=code)
    parts = urlsplit(request.GET['redirect_uri'])
    return render(request, 'mcp/authorize.html', {
        'page_title': _('Connect %(application)s') % {'application': client.name}, 'client': client, 'form': form,
        'has_assistants': assistants.exists(), 'return_host': parts.hostname if parts.scheme == 'https' else '',
    })


@login_required
def connection_revoke(request, connection_uuid):
    connection = Connection.objects.get_editable_or_404(request.user, uuid=connection_uuid)
    detail_url = reverse('assistant_detail', args=[connection.assistant.uuid])
    if request.method == 'POST':
        services.revoke_connection(Actor.from_request(request), connection)
        messages.success(request, _('Application disconnected.'))
        return redirect(detail_url)
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('Connected application'), 'object_name': connection.name, 'cancel_url': detail_url,
        'confirm_label': _('Disconnect'), 'confirm_icon': 'ti-plug-x',
        'consequences': [_('It can no longer act as %(name)s.') % {'name': connection.assistant}],
    })
