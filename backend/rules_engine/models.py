"""The review workflow, stored as rows so it can be changed without a deploy.

A `Status` is a state a case can be in. A `Transition` is one allowed move
between two statuses, with the rules for who may make it. Staff edit both in
the admin; `rules_engine.workflow` is how the rest of the code reads them.
"""

from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models

# Cases and their history store status codes and action names as plain text,
# so both are short, lowercase identifiers.
identifier = RegexValidator(
    r"^[a-z][a-z0-9_]*$",
    "Use lowercase letters, digits and underscores, starting with a letter.",
)

# Action names the case history already uses for events that are not moves.
RESERVED_ACTIONS = frozenset({"created", "updated"})


class Status(models.Model):
    """A state a case can be in.

    A status with no transitions leaving it is final. Statuses are never
    deleted and their codes never change, because cases and case history
    refer to them by code; to retire a status, remove the transitions into it.
    """

    code = models.CharField(
        max_length=16,
        unique=True,
        validators=[identifier],
        help_text="Stored on cases and in the API. Cannot be changed later.",
    )
    label = models.CharField(max_length=50, help_text="The name people see.")
    position = models.PositiveSmallIntegerField(
        default=0, help_text="Display order, lowest first."
    )
    is_initial = models.BooleanField(
        default=False, help_text="New cases start here. Exactly one status should."
    )
    allows_editing = models.BooleanField(
        default=False,
        help_text="Whether case details can be edited while a case is in this status.",
    )

    class Meta:
        ordering = ["position", "id"]
        verbose_name_plural = "statuses"
        constraints = [
            models.UniqueConstraint(
                fields=["is_initial"],
                condition=models.Q(is_initial=True),
                name="status_only_one_initial",
                violation_error_message="Another status is already the initial one.",
            ),
        ]

    def __str__(self) -> str:
        return self.label


class WhoMayAct(models.TextChoices):
    """Which users a transition is open to, by the one role there is."""

    ANYONE = "anyone", "Anyone"
    REVIEWERS = "reviewers", "Reviewers only"
    NON_REVIEWERS = "non_reviewers", "Non-reviewers only"


class Transition(models.Model):
    """One allowed move: `action` takes a case from `source` to `target`."""

    action = models.CharField(
        max_length=32,
        validators=[identifier],
        help_text="Sent by API clients and recorded in case history, e.g. 'approve'.",
    )
    label = models.CharField(max_length=50, help_text="The button text, e.g. 'Approve'.")
    source = models.ForeignKey(
        Status, on_delete=models.PROTECT, related_name="transitions_out"
    )
    target = models.ForeignKey(
        Status, on_delete=models.PROTECT, related_name="transitions_in"
    )
    who_may_act = models.CharField(
        max_length=16,
        choices=WhoMayAct.choices,
        default=WhoMayAct.ANYONE,
        help_text="Whether the action is restricted by the user's reviewer role.",
    )
    creator_excluded = models.BooleanField(
        default=False,
        help_text="The person who created the case may not take this action on it.",
    )
    note_required = models.BooleanField(default=False)
    position = models.PositiveSmallIntegerField(
        default=0, help_text="Display order among a status's actions, lowest first."
    )

    class Meta:
        ordering = ["source__position", "position", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["source", "action"],
                name="transition_one_per_action_per_source",
                violation_error_message="This status already has that action.",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.label}: {self.source} → {self.target}"

    def clean(self):
        if self.action in RESERVED_ACTIONS:
            raise ValidationError(
                {"action": f"'{self.action}' is reserved for case history."}
            )
