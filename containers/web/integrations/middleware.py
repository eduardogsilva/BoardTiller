from integrations.requests import log_request


class RequestLogMiddleware:
    """Keeps the requests made with the key of an integration, which the authentication of the API identifies."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if hasattr(request, 'integration'):
            log_request(request.integration, request, response.status_code)
        return response
