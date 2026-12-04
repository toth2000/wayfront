from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.utils.cache import patch_vary_headers


class TimingAllowOriginMiddleware:
    """Lets the frontend read the API's Server-Timing header from another origin.

    Browsers hide Server-Timing from cross-origin pages unless Timing-Allow-Origin names them.
    Only the CORS-allowed origins are echoed, never ``*``.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        response = self.get_response(request)
        origin = request.headers.get("Origin")
        if origin and origin in settings.CORS_ALLOWED_ORIGINS:
            response["Timing-Allow-Origin"] = origin
            patch_vary_headers(response, ("Origin",))
        return response
