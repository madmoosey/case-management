"""Every write to a case goes through this module.

Each function runs in one transaction, locks the case row, checks the rules
against the freshly read status, then writes the case and its history event
together. Either both are stored or neither is.

The rules themselves (statuses, transitions, who may do what) are configured
in the admin and read through `rules_engine.workflow`.
"""

from django.db import transaction

from rules_engine import workflow
from rules_engine.models import WhoMayAct
from rules_engine.workflow import TransitionRule, Workflow

from .models import Case, CaseEvent

EDITABLE_FIELDS = ("title", "description", "case_type", "priority", "member_reference")


class WorkflowError(Exception):
    """Base class for rule violations. `code` is stable and safe to show clients."""

    code = "workflow_error"


class UnknownAction(WorkflowError):
    code = "unknown_action"


class InvalidTransition(WorkflowError):
    code = "invalid_transition"


class NotPermitted(WorkflowError):
    code = "not_permitted"


class NoteRequired(WorkflowError):
    code = "note_required"


class CaseNotEditable(WorkflowError):
    code = "case_not_editable"


class WorkflowNotConfigured(WorkflowError):
    """The configured workflow cannot do what was asked, e.g. it has no
    initial status. Fixed in the admin, not by the caller."""

    code = "workflow_not_configured"


def permission_problem(transition: TransitionRule, case: Case, user) -> str | None:
    """Why `user` may not perform `transition` on `case`, or None if they may.

    Costs no query: the reviewer role is a column on the user, which every
    request has already loaded.
    """
    if transition.who_may_act == WhoMayAct.REVIEWERS and not user.is_reviewer:
        return f"Only reviewers can {transition.label.lower()}."
    if transition.who_may_act == WhoMayAct.NON_REVIEWERS and user.is_reviewer:
        return f"Reviewers cannot {transition.label.lower()}."
    if transition.creator_excluded and case.created_by_id == user.pk:
        return "This action cannot be taken by the person who created the case."
    return None


def _validate(case: Case) -> None:
    """Validate field values in Python, without touching the database.

    The check that the creator exists is skipped because it costs a query,
    and the creator is the authenticated user.
    """
    case.full_clean(exclude=["created_by"])


def _lock(case_id: int) -> Case:
    """Read the case and lock its row until the transaction ends.

    select_for_update serialises concurrent writers on PostgreSQL. SQLite
    ignores it, but allows only one writing transaction at a time anyway.
    The creator is fetched in the same query (for the response) but not
    locked: `of=("self",)` keeps the lock to the one case row.
    """
    return (
        Case.objects.select_related("created_by")
        .select_for_update(of=("self",))
        .get(pk=case_id)
    )


@transaction.atomic
def create_case(*, actor, **fields) -> Case:
    """Open a new case. Reviewers judge cases and do not raise them, so only
    non-reviewers may create one."""
    if actor.is_reviewer:
        raise NotPermitted("Reviewers cannot create cases.")
    initial = workflow.current().initial_status
    if initial is None:
        raise WorkflowNotConfigured(
            "No status is marked as the initial one, so cases cannot be created."
        )
    case = Case(created_by=actor, status=initial.code, **fields)
    _validate(case)
    case.save()
    CaseEvent.objects.create(
        case=case, action=CaseEvent.CREATED, to_status=case.status, actor=actor
    )
    return case


@transaction.atomic
def update_case(*, case_id: int, actor, changes: dict) -> Case:
    """Edit case details. Only statuses configured to allow editing do, so
    what a reviewer approved is what gets completed. Reviewers judge a case
    as it was put to them and may not edit one."""
    if actor.is_reviewer:
        raise NotPermitted("Reviewers cannot edit cases.")
    rules = workflow.current()
    case = _lock(case_id)
    status = rules.status(case.status)
    if status is None or not status.allows_editing:
        raise CaseNotEditable(
            f"Case details cannot be edited while the case is "
            f"{rules.status_label(case.status).lower()}."
        )
    changed = [
        name
        for name, value in changes.items()
        if name in EDITABLE_FIELDS and getattr(case, name) != value
    ]
    if not changed:
        return case
    for name in changed:
        setattr(case, name, changes[name])
    _validate(case)
    case.save(update_fields=[*changed, "updated_at"])
    CaseEvent.objects.create(
        case=case,
        action=CaseEvent.UPDATED,
        from_status=case.status,
        to_status=case.status,
        actor=actor,
        note="Changed: " + ", ".join(changed),
    )
    return case


def apply_transition(*, case_id: int, action: str, actor, note: str = "") -> Case:
    # One copy of the rules is used for the whole request, so a change made
    # in the admin part-way through cannot apply to half of it.
    rules = workflow.current()
    if not rules.transitions_named(action):
        raise UnknownAction(f"'{action}' is not a workflow action.")
    return _apply(rules, action, case_id, actor, note)


@transaction.atomic
def _apply(rules: Workflow, action: str, case_id: int, actor, note: str) -> Case:
    case = _lock(case_id)
    transition = rules.find(case.status, action)
    if transition is None:
        raise InvalidTransition(_wrong_status_message(rules, action, case.status))
    problem = permission_problem(transition, case, actor)
    if problem:
        raise NotPermitted(problem)
    note = note.strip()
    if transition.note_required and not note:
        raise NoteRequired(f"A note is required to {transition.label.lower()}.")

    case.status = transition.target
    case.save(update_fields=["status", "updated_at"])
    CaseEvent.objects.create(
        case=case,
        action=transition.action,
        from_status=transition.source,
        to_status=transition.target,
        actor=actor,
        note=note,
    )
    return case


def _wrong_status_message(rules: Workflow, action: str, current_status: str) -> str:
    """E.g. "Cannot approve: the case is open, not in review."."""
    candidates = rules.transitions_named(action)
    needed = " or ".join(
        rules.status_label(transition.source).lower() for transition in candidates
    )
    return (
        f"Cannot {candidates[0].label.lower()}: the case is "
        f"{rules.status_label(current_status).lower()}, not {needed}."
    )
