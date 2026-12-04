from django.contrib.auth import get_user_model
from rest_framework import serializers

from rules_engine import workflow

from .services import permission_problem
from .models import NOTE_MAX_LENGTH, Case, CaseEvent


class UserSerializer(serializers.ModelSerializer):
    name = serializers.SerializerMethodField()

    class Meta:
        model = get_user_model()
        fields = ["id", "username", "name"]

    def get_name(self, user) -> str:
        return user.get_full_name() or user.username


class UserWithRoleSerializer(UserSerializer):
    class Meta(UserSerializer.Meta):
        fields = [*UserSerializer.Meta.fields, "is_reviewer"]


class CaseEventSerializer(serializers.ModelSerializer):
    actor = UserSerializer(read_only=True)

    class Meta:
        model = CaseEvent
        fields = ["id", "action", "from_status", "to_status", "actor", "note", "created_at"]


class CaseListSerializer(serializers.ModelSerializer):
    """A list row: only what a list shows. Long text stays out of list
    responses and is not read from the database for them."""

    reference = serializers.CharField(read_only=True)
    created_by = UserSerializer(read_only=True)

    class Meta:
        model = Case
        fields = [
            "id",
            "reference",
            "title",
            "case_type",
            "priority",
            "status",
            "created_by",
            "created_at",
            "updated_at",
        ]


class CaseSerializer(CaseListSerializer):
    """One case in full, and the input format. `status` is read-only: it only
    changes through the transitions endpoint. History is a separate, paginated
    endpoint because it grows without bound."""

    available_actions = serializers.SerializerMethodField()

    class Meta(CaseListSerializer.Meta):
        fields = [
            *CaseListSerializer.Meta.fields,
            "description",
            "member_reference",
            "available_actions",
        ]
        read_only_fields = ["status"]

    def get_available_actions(self, case) -> list[dict]:
        """The moves possible from the current status, and whether the caller
        may make each one. Advisory only: the service re-checks on every write."""
        user = self.context["request"].user
        actions = []
        for transition in workflow.current().transitions_from(case.status):
            problem = permission_problem(transition, case, user)
            actions.append(
                {
                    "action": transition.action,
                    "label": transition.label,
                    "note_required": transition.note_required,
                    "allowed": problem is None,
                    "reason": problem,
                }
            )
        return actions


class TransitionSerializer(serializers.Serializer):
    action = serializers.CharField()
    note = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=NOTE_MAX_LENGTH
    )
