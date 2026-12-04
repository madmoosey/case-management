from django.conf import settings
from django.core.validators import MaxLengthValidator, RegexValidator
from django.db import models

# Free text is bounded so one request or one row cannot be arbitrarily large.
DESCRIPTION_MAX_LENGTH = 10_000
NOTE_MAX_LENGTH = 2_000


class Case(models.Model):
    """A clinical case moving through review.

    `status` is the current state; `CaseEvent` rows are the record of how it
    got there. Status is only ever changed by `cases.services`, in the same
    transaction that writes the matching event.

    `status` holds the code of a `rules_engine.Status`. The set of statuses
    is configured data, so it is the service, not a database constraint, that
    keeps a case within it.
    """

    class CaseType(models.TextChoices):
        PRIOR_AUTHORIZATION = "prior_authorization", "Prior authorization"
        CLAIM_REVIEW = "claim_review", "Claim review"
        APPEAL = "appeal", "Appeal"

    class Priority(models.TextChoices):
        ROUTINE = "routine", "Routine"
        URGENT = "urgent", "Urgent"

    title = models.CharField(max_length=200)
    description = models.TextField(
        blank=True, validators=[MaxLengthValidator(DESCRIPTION_MAX_LENGTH)]
    )
    case_type = models.CharField(max_length=32, choices=CaseType.choices)
    priority = models.CharField(
        max_length=16, choices=Priority.choices, default=Priority.ROUTINE
    )
    # An opaque identifier from the member system. Deliberately not a name,
    # date of birth or other direct identifier.
    member_reference = models.CharField(
        max_length=32,
        validators=[
            RegexValidator(
                r"^[A-Z0-9][A-Z0-9-]{3,31}$",
                "Use an internal member ID (4-32 capital letters, digits or hyphens), "
                "not a name.",
            )
        ],
    )
    status = models.CharField(max_length=16)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="cases_created"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Newest first. Ids increase with creation time, so ordering by id gives
        # the same result as ordering by created_at while reading straight off
        # the primary key, with no sort.
        ordering = ["-id"]
        indexes = [
            # "Newest cases in status X" reads the first rows of this index.
            models.Index(fields=["status", "-id"], name="case_status_newest"),
        ]

    def __str__(self) -> str:
        return f"{self.reference} {self.title}"

    @property
    def reference(self) -> str:
        return f"CASE-{self.pk:06d}"


class ImmutableQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise TypeError("Case history is append-only.")

    def delete(self):
        raise TypeError("Case history is append-only.")


class CaseEvent(models.Model):
    """One entry in a case's history. Rows are inserted and never changed."""

    CREATED = "created"
    UPDATED = "updated"

    # No single-column index: the (case, id) index below covers lookups by case.
    case = models.ForeignKey(
        Case, on_delete=models.PROTECT, related_name="events", db_index=False
    )
    # "created", "updated", or a workflow action name such as "approve".
    action = models.CharField(max_length=32)
    from_status = models.CharField(max_length=16, blank=True)
    to_status = models.CharField(max_length=16)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    note = models.TextField(blank=True, validators=[MaxLengthValidator(NOTE_MAX_LENGTH)])
    created_at = models.DateTimeField(auto_now_add=True)

    objects = ImmutableQuerySet.as_manager() # Use the immutable queryset to prevent updates and deletions.

    class Meta:
        # Oldest first; ids are assigned in the order events happen.
        ordering = ["id"]
        indexes = [
            # One case's history, in order, straight from the index.
            models.Index(fields=["case", "id"], name="caseevent_case_order"),
        ]

    def __str__(self) -> str:
        return f"{self.case_id}: {self.action} -> {self.to_status}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise TypeError("Case history is append-only.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("Case history is append-only.")
