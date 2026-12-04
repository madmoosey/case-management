"""Read access to the configured workflow.

    rules = workflow.current()
    rules.transitions_from("in_review")

The rules live in the database (see models.py) but are consulted on nearly
every request, so each server process keeps a copy in memory. Reading the
rules therefore costs no query on the request path.

A change made in the admin reaches every process with no deploy or restart.
The process that saved it announces it over Redis (see broadcast.py) and all
processes drop their copy within milliseconds. Each process also re-reads its
copy once it is `WORKFLOW_REFRESH_SECONDS` old, which is how a change arrives
when Redis is not configured or an announcement is missed.

The copy is made of plain immutable values, so a request that has taken it
sees one consistent set of rules from start to finish.
"""

import time
from dataclasses import dataclass

from django.conf import settings
from django.db import transaction
from django.db.models.signals import post_delete, post_save

from . import broadcast
from .models import Status, Transition


@dataclass(frozen=True)
class StatusRule:
    code: str
    label: str
    is_initial: bool
    allows_editing: bool


@dataclass(frozen=True)
class TransitionRule:
    action: str
    label: str
    source: str  # status code
    target: str  # status code
    who_may_act: str  # a models.WhoMayAct value
    creator_excluded: bool
    note_required: bool


class Workflow:
    """The statuses and transitions as they were when this object was loaded."""

    def __init__(self, statuses: list[StatusRule], transitions: list[TransitionRule]):
        self.statuses = tuple(statuses)
        self.transitions = tuple(transitions)
        self._status_by_code = {status.code: status for status in statuses}
        self._transitions_by_source: dict[str, list[TransitionRule]] = {}
        self._transitions_by_action: dict[str, list[TransitionRule]] = {}
        for transition in transitions:
            self._transitions_by_source.setdefault(transition.source, []).append(transition)
            self._transitions_by_action.setdefault(transition.action, []).append(transition)

    @property
    def initial_status(self) -> StatusRule | None:
        """Where new cases start, or None if no status is marked initial."""
        for status in self.statuses:
            if status.is_initial:
                return status
        return None

    def status(self, code: str) -> StatusRule | None:
        return self._status_by_code.get(code)

    def status_label(self, code: str) -> str:
        status = self.status(code)
        return status.label if status else code

    def transitions_from(self, status_code: str) -> tuple[TransitionRule, ...]:
        return tuple(self._transitions_by_source.get(status_code, ()))

    def transitions_named(self, action: str) -> tuple[TransitionRule, ...]:
        """Every transition with this action name, whatever status it leaves."""
        return tuple(self._transitions_by_action.get(action, ()))

    def find(self, status_code: str, action: str) -> TransitionRule | None:
        """The transition `action` makes from `status_code`, if there is one."""
        for transition in self.transitions_from(status_code):
            if transition.action == action:
                return transition
        return None


def load() -> Workflow:
    """Read the whole workflow from the database, in two queries."""
    statuses = [
        StatusRule(
            code=status.code,
            label=status.label,
            is_initial=status.is_initial,
            allows_editing=status.allows_editing,
        )
        for status in Status.objects.all()
    ]
    transitions = [
        TransitionRule(
            action=transition.action,
            label=transition.label,
            source=transition.source.code,
            target=transition.target.code,
            who_may_act=transition.who_may_act,
            creator_excluded=transition.creator_excluded,
            note_required=transition.note_required,
        )
        for transition in Transition.objects.select_related("source", "target")
    ]
    return Workflow(statuses, transitions)


# The in-memory copy and when it was read, replaced together in one assignment
# so that concurrent threads never see one without the other.
_remembered: tuple[Workflow, float] | None = None


def current() -> Workflow:
    """The workflow to apply now: the in-memory copy, re-read if it is old."""
    broadcast.listen_for_changes(on_change=forget)
    if _remembered is not None:
        workflow, loaded_at = _remembered
        if time.monotonic() - loaded_at < settings.WORKFLOW_REFRESH_SECONDS:
            return workflow
    return reload()


def reload() -> Workflow:
    """Read the workflow from the database now and remember it."""
    global _remembered
    workflow = load()
    _remembered = (workflow, time.monotonic())
    return workflow


def forget() -> None:
    """Drop the in-memory copy, so the next use reads the database."""
    global _remembered
    _remembered = None


def forget_when_rules_change() -> None:
    """Make a saved rule change apply immediately: in this process by
    forgetting its copy, and in every other by announcing the change."""

    def rules_changed():
        forget()
        broadcast.announce_change()

    def forget_after_commit(**kwargs):
        # Wait for the commit: forgetting earlier would let a process
        # re-read, and remember, the rules as they were before the change.
        transaction.on_commit(rules_changed)

    for model in (Status, Transition):
        post_save.connect(forget_after_commit, sender=model, weak=False)
        post_delete.connect(forget_after_commit, sender=model, weak=False)
