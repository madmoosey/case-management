from django.contrib.auth import get_user_model
from django.db import connection
from rest_framework import exceptions, generics, permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from rules_engine import workflow

from .services import create_case, update_case, apply_transition
from .models import Case, CaseEvent
from .pagination import CaseCursorPagination, HistoryCursorPagination
from .serializers import (
    CaseEventSerializer,
    CaseListSerializer,
    CaseSerializer,
    TransitionSerializer,
    UserWithRoleSerializer,
)

USER_COLUMNS = ("id", "username", "first_name", "last_name")
LIST_COLUMNS = (
    "id", "title", "case_type", "priority", "status", "created_at", "updated_at",
    "created_by", *(f"created_by__{column}" for column in USER_COLUMNS),
)  # fmt: skip


class CaseViewSet(viewsets.GenericViewSet):
    """Views validate input and shape output; rules live in `services`.

    Each endpoint has a query budget, asserted in tests/test_performance.py.
    Writes return the case as the service left it, with no re-read.

    There is intentionally no PUT (status would be ambiguous) and no DELETE
    (cases are records; a mistaken case is rejected, not erased).
    """

    lookup_value_regex = r"\d+"
    pagination_class = CaseCursorPagination

    def _respond(self, case: Case, http_status=status.HTTP_200_OK) -> Response:
        data = CaseSerializer(case, context=self.get_serializer_context()).data
        return Response(data, status=http_status)

    def list(self, request):
        """Newest first. `?status=` filters; `?cursor=` continues a listing."""
        queryset = Case.objects.select_related("created_by").only(*LIST_COLUMNS)
        wanted = request.query_params.get("status")
        if wanted is not None:
            if workflow.current().status(wanted) is None:
                raise exceptions.ValidationError({"status": f"'{wanted}' is not a status."})
            queryset = queryset.filter(status=wanted)
        page = self.paginate_queryset(queryset)
        return self.get_paginated_response(CaseListSerializer(page, many=True).data)

    def create(self, request):
        serializer = CaseSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        case = create_case(actor=request.user, **serializer.validated_data)
        return self._respond(case, status.HTTP_201_CREATED)

    def retrieve(self, request, pk=None):
        return self._respond(Case.objects.select_related("created_by").get(pk=pk))

    def partial_update(self, request, pk=None):
        serializer = CaseSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        case = update_case(
            case_id=int(pk), actor=request.user, changes=serializer.validated_data
        )
        return self._respond(case)

    @action(detail=True, methods=["post"])
    def transitions(self, request, pk=None):
        """Move the case along the workflow: `{"action": "approve", "note": ""}`."""
        serializer = TransitionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        case = apply_transition(
            case_id=int(pk), actor=request.user, **serializer.validated_data
        )
        return self._respond(case)

    @action(detail=True, pagination_class=HistoryCursorPagination)
    def history(self, request, pk=None):
        """The case's events, most recent first, a page at a time."""
        events = (
            CaseEvent.objects.filter(case_id=pk)
            .select_related("actor")
            .only("id", "action", "from_status", "to_status", "note", "created_at",
                  "actor", *(f"actor__{column}" for column in USER_COLUMNS))
        )  # fmt: skip
        page = self.paginate_queryset(events)
        # Every case has at least a "created" event, so an empty first page
        # means there is no such case. Only that rare path costs a second query.
        if not page and not Case.objects.filter(pk=pk).exists():
            raise exceptions.NotFound()
        return self.get_paginated_response(CaseEventSerializer(page, many=True).data)


class DemoUserList(generics.ListAPIView):
    """The seeded users, so the UI can offer its "acting as" picker."""

    serializer_class = UserWithRoleSerializer
    permission_classes = [permissions.AllowAny]
    pagination_class = None
    queryset = (
        get_user_model()
        .objects.filter(is_active=True, is_superuser=False)
        .order_by("username")
    )


class HealthView(APIView):
    """For the container healthcheck: is the process up and can it reach its
    database?"""

    authentication_classes = []
    permission_classes = [permissions.AllowAny]
    throttle_classes = []

    def get(self, request):
        connection.ensure_connection()
        return Response({"status": "ok"})
