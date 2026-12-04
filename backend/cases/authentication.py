from django.contrib.auth import get_user_model
from rest_framework import authentication, exceptions

HEADER = "X-Demo-User"


class DemoHeaderAuthentication(authentication.BaseAuthentication):
    """Identify the caller from an `X-Demo-User: <username>` header.

    There is no password: whoever sends the header is believed. That lets the
    workflow's role rules be exercised locally, and it is why this build must
    only ever listen on localhost. Everything downstream uses `request.user`,
    so adding real sign-in later means replacing this one class.
    """

    def authenticate(self, request):
        username = request.headers.get(HEADER)
        if not username:
            return None
        user = get_user_model().objects.filter(username=username, is_active=True).first()
        if user is None:
            raise exceptions.AuthenticationFailed(f"Unknown demo user '{username}'.")
        return (user, None)

    def authenticate_header(self, request):
        # Any value makes DRF answer 401 rather than 403 when nobody is identified.
        return "DemoUser"
