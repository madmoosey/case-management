"""Translate workflow rule violations into HTTP responses.

    400  the request itself is wrong (unknown action, missing note)
    403  this user may not do this
    409  the request is fine but the case, or the configured workflow, is in
         the wrong state for it
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

from .services import (
    CaseNotEditable,
    InvalidTransition,
    NotPermitted,
    NoteRequired,
    UnknownAction,
    WorkflowError,
    WorkflowNotConfigured,
)
from .models import Case

STATUS_BY_ERROR = {
    UnknownAction: status.HTTP_400_BAD_REQUEST,
    NoteRequired: status.HTTP_400_BAD_REQUEST,
    NotPermitted: status.HTTP_403_FORBIDDEN,
    InvalidTransition: status.HTTP_409_CONFLICT,
    CaseNotEditable: status.HTTP_409_CONFLICT,
    WorkflowNotConfigured: status.HTTP_409_CONFLICT,
}


def exception_handler(exc, context):
    if isinstance(exc, WorkflowError):
        return Response(
            {"code": exc.code, "detail": str(exc)},
            status=STATUS_BY_ERROR.get(type(exc), status.HTTP_400_BAD_REQUEST),
        )
    if isinstance(exc, Case.DoesNotExist):
        exc = exceptions.NotFound()
    if isinstance(exc, DjangoValidationError):
        # Model validation raised by a service after serializer validation passed.
        detail = exc.message_dict if hasattr(exc, "error_dict") else exc.messages
        return Response(detail, status=status.HTTP_400_BAD_REQUEST)
    return drf_exception_handler(exc, context)
