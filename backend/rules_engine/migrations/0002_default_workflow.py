from django.db import migrations

# code, label, is_initial, allows_editing
STATUSES = [
    ("open", "Open", True, True),
    ("in_review", "In review", False, False),
    ("approved", "Approved", False, False),
    ("rejected", "Rejected", False, False),
    ("completed", "Completed", False, False),
]

# action, label, source, target, is a review decision, note required
#
# A review decision must be made by a reviewer who did not create the case.
TRANSITIONS = [
    ("submit", "Submit for review", "open", "in_review", False, False),
    ("approve", "Approve", "in_review", "approved", True, False),
    ("request_changes", "Request changes", "in_review", "open", True, True),
    ("reject", "Reject", "in_review", "rejected", True, True),
    ("complete", "Complete", "approved", "completed", False, False),
]


def create_default_workflow(apps, schema_editor):
    Status = apps.get_model("rules_engine", "Status")
    Transition = apps.get_model("rules_engine", "Transition")

    if Status.objects.exists():
        return

    status_by_code = {}
    for position, (code, label, is_initial, allows_editing) in enumerate(STATUSES):
        status_by_code[code] = Status.objects.create(
            code=code,
            label=label,
            position=position,
            is_initial=is_initial,
            allows_editing=allows_editing,
        )

    for position, (action, label, source, target, review_decision, note_required) in enumerate(
        TRANSITIONS
    ):
        Transition.objects.create(
            action=action,
            label=label,
            source=status_by_code[source],
            target=status_by_code[target],
            reviewer_only=review_decision,
            creator_excluded=review_decision,
            note_required=note_required,
            position=position,
        )


class Migration(migrations.Migration):
    """The workflow every environment starts with:

        open ──submit──▶ in_review ──approve──▶ approved ──complete──▶ completed
          ▲                 │  │
          └─request_changes─┘  └──reject──▶ rejected

    From here on it is data, edited in the admin. This migration only fills
    an empty table, so it never overwrites a workflow someone has configured.
    """

    dependencies = [
        ("rules_engine", "0001_initial"),
    ]

    operations = [migrations.RunPython(create_default_workflow, migrations.RunPython.noop)]
