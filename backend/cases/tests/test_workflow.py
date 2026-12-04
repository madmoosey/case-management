"""The default workflow's rules, exercised through the service layer.

The workflow is configured data (see rules_engine). These tests run against
the one every environment starts with, created by a rules_engine migration.
"""

from unittest import mock

from django.core.exceptions import ValidationError
from django.test import TestCase

from cases import services
from cases.models import Case, CaseEvent
from rules_engine import workflow

from .helpers import advance, make_case, make_user


class WorkflowTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ops = make_user("ops")
        cls.other_ops = make_user("other-ops")
        cls.reviewer = make_user("reviewer", reviewer=True)

    def assert_unchanged(self, case, status, event_count):
        """A refused action must leave neither a status change nor an event."""
        case.refresh_from_db()
        self.assertEqual(case.status, status)
        self.assertEqual(case.events.count(), event_count)


class HappyPathTests(WorkflowTestCase):
    def test_new_case_is_open_with_a_created_event(self):
        case = make_case(self.ops)

        self.assertEqual(case.status, "open")
        event = case.events.get()
        self.assertEqual(
            (event.action, event.from_status, event.to_status, event.actor),
            ("created", "", "open", self.ops),
        )

    def test_case_moves_from_creation_to_completion(self):
        case = make_case(self.ops)
        advance(
            case,
            ("submit", self.ops),
            ("approve", self.reviewer, "Meets criteria."),
            ("complete", self.other_ops),
        )

        case.refresh_from_db()
        self.assertEqual(case.status, "completed")
        self.assertEqual(
            list(case.events.values_list("action", "from_status", "to_status")),
            [
                ("created", "", "open"),
                ("submit", "open", "in_review"),
                ("approve", "in_review", "approved"),
                ("complete", "approved", "completed"),
            ],
        )
        approval = case.events.get(action="approve")
        self.assertEqual(approval.actor, self.reviewer)
        self.assertEqual(approval.note, "Meets criteria.")

    def test_case_returned_for_changes_can_be_resubmitted_and_approved(self):
        case = make_case(self.ops)
        advance(
            case,
            ("submit", self.ops),
            ("request_changes", self.reviewer, "Missing clinical notes."),
        )
        case.refresh_from_db()
        self.assertEqual(case.status, "open")

        advance(case, ("submit", self.ops), ("approve", self.reviewer))
        case.refresh_from_db()
        self.assertEqual(case.status, "approved")

    def test_reviewer_can_reject_with_a_note(self):
        case = make_case(self.ops)
        advance(case, ("submit", self.ops), ("reject", self.reviewer, "Not covered."))

        case.refresh_from_db()
        self.assertEqual(case.status, "rejected")


class InvalidProgressionTests(WorkflowTestCase):
    def test_case_cannot_be_completed_without_approval(self):
        """The stated business rule: no route to completed skips review and approval."""
        open_case = make_case(self.ops)
        in_review = advance(make_case(self.ops), ("submit", self.ops))
        rejected = advance(
            make_case(self.ops), ("submit", self.ops), ("reject", self.reviewer, "No.")
        )

        for case in (open_case, in_review, rejected):
            with self.subTest(status=case.status):
                status, events = case.status, case.events.count()
                with self.assertRaises(services.InvalidTransition):
                    services.apply_transition(
                        case_id=case.pk, action="complete", actor=self.reviewer
                    )
                self.assert_unchanged(case, status, events)

    def test_every_action_is_refused_from_every_status_it_does_not_start_from(self):
        """Exhaustive over the configured transitions, so every one of them is
        covered without anyone remembering to add a test."""
        rules = workflow.current()
        reachable = {
            "open": [],
            "in_review": [("submit", self.ops)],
            "approved": [("submit", self.ops), ("approve", self.reviewer)],
            "rejected": [("submit", self.ops), ("reject", self.reviewer, "No.")],
            "completed": [
                ("submit", self.ops),
                ("approve", self.reviewer),
                ("complete", self.ops),
            ],
        }
        self.assertEqual(set(reachable), {status.code for status in rules.statuses})

        for status, steps in reachable.items():
            case = advance(make_case(self.ops), *steps)
            events = case.events.count()
            for transition in rules.transitions:
                if transition.source == status:
                    continue
                with self.subTest(status=status, action=transition.action):
                    with self.assertRaises(services.InvalidTransition):
                        services.apply_transition(
                            case_id=case.pk,
                            action=transition.action,
                            actor=self.reviewer,
                            note="note",
                        )
                    self.assert_unchanged(case, status, events)

    def test_terminal_statuses_have_no_way_out(self):
        for status in ("rejected", "completed"):
            self.assertEqual(workflow.current().transitions_from(status), ())

    def test_completed_is_only_reachable_from_approved_and_approved_only_from_review(self):
        transitions = workflow.current().transitions
        sources = lambda target: {t.source for t in transitions if t.target == target}
        self.assertEqual(sources("completed"), {"approved"})
        self.assertEqual(sources("approved"), {"in_review"})

    def test_repeating_an_action_is_refused(self):
        """A double-click or a retry must not record the step twice."""
        case = advance(make_case(self.ops), ("submit", self.ops), ("approve", self.reviewer))

        with self.assertRaises(services.InvalidTransition):
            services.apply_transition(case_id=case.pk, action="approve", actor=self.reviewer)
        self.assert_unchanged(case, "approved", 3)

    def test_unknown_action_is_refused(self):
        case = make_case(self.ops)
        with self.assertRaises(services.UnknownAction):
            services.apply_transition(case_id=case.pk, action="teleport", actor=self.ops)
        self.assert_unchanged(case, "open", 1)


class ReviewPermissionTests(WorkflowTestCase):
    def test_non_reviewer_cannot_make_review_decisions(self):
        case = advance(make_case(self.ops), ("submit", self.ops))

        for action in ("approve", "reject", "request_changes"):
            with self.subTest(action=action):
                with self.assertRaises(services.NotPermitted):
                    services.apply_transition(
                        case_id=case.pk, action=action, actor=self.other_ops, note="note"
                    )
        self.assert_unchanged(case, "in_review", 2)

    def test_reviewer_cannot_submit_a_case_for_review(self):
        case = make_case(self.ops)

        with self.assertRaisesMessage(
            services.NotPermitted, "Reviewers cannot submit for review."
        ):
            services.apply_transition(case_id=case.pk, action="submit", actor=self.reviewer)
        self.assert_unchanged(case, "open", 1)

    def test_reviewer_cannot_create_a_case(self):
        with self.assertRaises(services.NotPermitted):
            make_case(self.reviewer)
        self.assertEqual(Case.objects.count(), 0)
        self.assertEqual(CaseEvent.objects.count(), 0)

    def test_someone_who_became_a_reviewer_cannot_approve_a_case_they_created(self):
        """Reviewers cannot create cases, but a creator can be made one later."""
        promoted = make_user("promoted")
        case = advance(make_case(promoted), ("submit", promoted))
        promoted.is_reviewer = True
        promoted.save()

        with self.assertRaises(services.NotPermitted):
            services.apply_transition(case_id=case.pk, action="approve", actor=promoted)
        self.assert_unchanged(case, "in_review", 2)

    def test_reject_and_request_changes_require_a_note(self):
        case = advance(make_case(self.ops), ("submit", self.ops))

        for action in ("reject", "request_changes"):
            with self.subTest(action=action):
                with self.assertRaises(services.NoteRequired):
                    services.apply_transition(
                        case_id=case.pk, action=action, actor=self.reviewer, note="   "
                    )
        self.assert_unchanged(case, "in_review", 2)


class EditingTests(WorkflowTestCase):
    def test_open_case_can_be_edited_and_the_edit_is_recorded(self):
        case = make_case(self.ops)
        services.update_case(case_id=case.pk, actor=self.other_ops, changes={"title": "New"})

        case.refresh_from_db()
        self.assertEqual(case.title, "New")
        event = case.events.last()
        self.assertEqual((event.action, event.actor, event.note), ("updated", self.other_ops, "Changed: title"))

    def test_reviewer_cannot_edit_a_case(self):
        case = make_case(self.ops)

        with self.assertRaisesMessage(services.NotPermitted, "Reviewers cannot edit cases."):
            services.update_case(case_id=case.pk, actor=self.reviewer, changes={"title": "New"})
        case.refresh_from_db()
        self.assertEqual(case.title, "MRI authorization")
        self.assert_unchanged(case, "open", 1)

    def test_edit_with_no_real_change_records_nothing(self):
        case = make_case(self.ops)
        services.update_case(case_id=case.pk, actor=self.ops, changes={"title": case.title})
        self.assertEqual(case.events.count(), 1)

    def test_case_cannot_be_edited_once_submitted(self):
        """Otherwise what was approved could differ from what is completed."""
        case = advance(make_case(self.ops), ("submit", self.ops), ("approve", self.reviewer))

        with self.assertRaises(services.CaseNotEditable):
            services.update_case(case_id=case.pk, actor=self.ops, changes={"title": "Swapped"})
        case.refresh_from_db()
        self.assertEqual(case.title, "MRI authorization")

    def test_status_cannot_be_changed_by_editing(self):
        case = make_case(self.ops)
        services.update_case(case_id=case.pk, actor=self.ops, changes={"status": "completed"})
        self.assert_unchanged(case, "open", 1)


class DataIntegrityTests(WorkflowTestCase):
    def test_status_and_history_are_written_together_or_not_at_all(self):
        case = advance(make_case(self.ops), ("submit", self.ops))

        with mock.patch.object(CaseEvent.objects, "create", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                services.apply_transition(case_id=case.pk, action="approve", actor=self.reviewer)

        self.assert_unchanged(case, "in_review", 2)

    def test_current_status_always_matches_the_latest_event(self):
        case = make_case(self.ops)
        steps = [
            ("submit", self.ops),
            ("request_changes", self.reviewer, "Fix."),
            ("submit", self.ops),
            ("approve", self.reviewer),
            ("complete", self.ops),
        ]
        for step in steps:
            advance(case, step)
            case.refresh_from_db()
            self.assertEqual(case.status, case.events.last().to_status)

    def test_history_cannot_be_edited_or_deleted(self):
        case = make_case(self.ops)
        event = case.events.get()

        event.note = "rewritten"
        with self.assertRaises(TypeError):
            event.save()
        with self.assertRaises(TypeError):
            event.delete()
        with self.assertRaises(TypeError):
            CaseEvent.objects.filter(case=case).update(note="rewritten")
        with self.assertRaises(TypeError):
            CaseEvent.objects.filter(case=case).delete()
        self.assertEqual(CaseEvent.objects.get(pk=event.pk).note, "")

    def test_invalid_case_data_creates_nothing(self):
        with self.assertRaises(ValidationError):
            make_case(self.ops, member_reference="Jane Doe")
        self.assertEqual(Case.objects.count(), 0)
        self.assertEqual(CaseEvent.objects.count(), 0)
