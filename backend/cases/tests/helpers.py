from django.contrib.auth import get_user_model

from cases import services
from cases.models import Case


def make_user(username: str, *, reviewer: bool = False):
    return get_user_model().objects.create(username=username, is_reviewer=reviewer)


CASE_FIELDS = {
    "title": "MRI authorization",
    "description": "Synthetic test case.",
    "case_type": Case.CaseType.PRIOR_AUTHORIZATION,
    "priority": Case.Priority.ROUTINE,
    "member_reference": "MBR-000001",
}


def make_case(actor, **overrides) -> Case:
    return services.create_case(actor=actor, **{**CASE_FIELDS, **overrides})


def advance(case: Case, *steps) -> Case:
    """Apply (action, actor) or (action, actor, note) steps in order."""
    for action, actor, *note in steps:
        case = services.apply_transition(
            case_id=case.pk, action=action, actor=actor, note=note[0] if note else ""
        )
    return case
