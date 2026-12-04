"""
Middleware to enforce a maximum request body size. This is a safeguard against excessively large requests that could impact server performance.
"""

from django.conf import settings
from django.http import JsonResponse


class MaxBodySizeMiddleware:
    """Refuse oversized request bodies before reading them.

    The API only accepts small JSON documents. Django's own upload limit does
    not apply to how REST framework reads a body, so this is enforced here
    (and again at the proxy, which also covers bodies sent without a length).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            length = int(request.META.get("CONTENT_LENGTH") or 0)
        except ValueError:
            length = 0
        if length > settings.MAX_REQUEST_BODY_BYTES:
            return JsonResponse(
                {"code": "request_too_large", "detail": "Request body is too large."},
                status=413,
            )
        return self.get_response(request)
