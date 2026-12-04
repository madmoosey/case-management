"""The HTTP contract: status codes, response shapes, and that the API cannot
be used to get around the workflow."""

from unittest import mock

from django.core.cache import cache
from rest_framework.test import APITestCase
from rest_framework.throttling import UserRateThrottle

from cases.models import Case, CaseEvent
from cases.pagination import CaseCursorPagination, HistoryCursorPagination
from rules_engine import workflow
from rules_engine.models import Status

from .helpers import CASE_FIELDS, advance, make_case, make_user


class ApiTestCase(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ops = make_user("ops")
        cls.reviewer = make_user("reviewer", reviewer=True)

    def setUp(self):
        self.client.force_authenticate(self.ops)

    def transition(self, case, action, note=None, user=None):
        if user is not None:
            self.client.force_authenticate(user)
        body = {"action": action} if note is None else {"action": action, "note": note}
        return self.client.post(f"/api/cases/{case.pk}/transitions/", body)


class CaseCrudTests(ApiTestCase):
    def history(self, case_id):
        return self.client.get(f"/api/cases/{case_id}/history/").data["results"]

    def test_create_returns_the_open_case_and_records_its_creation(self):
        response = self.client.post("/api/cases/", CASE_FIELDS)

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["status"], "open")
        self.assertEqual(response.data["created_by"]["username"], "ops")
        self.assertRegex(response.data["reference"], r"^CASE-\d{6}$")
        self.assertEqual(
            [e["action"] for e in self.history(response.data["id"])], ["created"]
        )

    def test_reviewer_cannot_create_a_case(self):
        self.client.force_authenticate(self.reviewer)
        response = self.client.post("/api/cases/", CASE_FIELDS)

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["code"], "not_permitted")
        self.assertEqual(Case.objects.count(), 0)

    def test_create_ignores_a_client_supplied_status(self):
        response = self.client.post("/api/cases/", {**CASE_FIELDS, "status": "completed"})

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Case.objects.get().status, "open")

    def test_create_rejects_invalid_data_field_by_field(self):
        response = self.client.post(
            "/api/cases/", {"title": "", "case_type": "surgery", "member_reference": "Jane Doe"}
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(set(response.data), {"title", "case_type", "member_reference"})
        self.assertEqual(Case.objects.count(), 0)

    def test_list_is_newest_first_slim_and_filters_by_status(self):
        make_case(self.ops, title="Open one")
        advance(make_case(self.ops, title="Submitted one"), ("submit", self.ops))

        everything = self.client.get("/api/cases/").data
        self.assertEqual([c["title"] for c in everything["results"]], ["Submitted one", "Open one"])
        # List rows carry no long text and no total count.
        self.assertNotIn("description", everything["results"][0])
        self.assertNotIn("count", everything)

        filtered = self.client.get("/api/cases/", {"status": "in_review"})
        self.assertEqual([c["title"] for c in filtered.data["results"]], ["Submitted one"])

    def test_list_rejects_an_unknown_status_filter(self):
        """Silently ignoring it would return every case instead of none."""
        response = self.client.get("/api/cases/", {"status": "archived"})
        self.assertEqual(response.status_code, 400)

    def test_list_pages_by_cursor_without_gaps_or_repeats(self):
        for number in range(7):
            make_case(self.ops, title=f"Case {number}")

        seen, url = [], "/api/cases/?page_size=3"
        while url:
            page = self.client.get(url).data
            self.assertLessEqual(len(page["results"]), 3)
            seen += [c["title"] for c in page["results"]]
            url = page["next"]

        self.assertEqual(seen, [f"Case {number}" for number in reversed(range(7))])

    def test_page_size_is_capped(self):
        for _ in range(3):
            make_case(self.ops)
        with mock.patch.object(CaseCursorPagination, "max_page_size", 2):
            page = self.client.get("/api/cases/?page_size=1000").data
        self.assertEqual(len(page["results"]), 2)

    def test_an_unreadable_cursor_is_404(self):
        self.assertEqual(self.client.get("/api/cases/?cursor=garbage").status_code, 404)

    def test_history_page_size_is_capped(self):
        case = make_case(self.ops)
        CaseEvent.objects.bulk_create(
            CaseEvent(case=case, action="updated", from_status="open",
                      to_status="open", actor=self.ops)
            for _ in range(HistoryCursorPagination.max_page_size + 5)
        )  # fmt: skip

        page = self.client.get(f"/api/cases/{case.pk}/history/?page_size=1000").data
        self.assertEqual(len(page["results"]), HistoryCursorPagination.max_page_size)

    def test_unavailable_actions_say_why(self):
        case = advance(make_case(self.ops), ("submit", self.ops))

        as_ops = self.client.get(f"/api/cases/{case.pk}/").data
        self.assertEqual(
            {a["action"]: a["reason"] for a in as_ops["available_actions"]},
            {
                "approve": "Only reviewers can approve.",
                "request_changes": "Only reviewers can request changes.",
                "reject": "Only reviewers can reject.",
            },
        )

    def test_a_creator_who_became_a_reviewer_is_told_why_they_cannot_decide(self):
        promoted = make_user("promoted")
        case = advance(make_case(promoted), ("submit", promoted))
        promoted.is_reviewer = True
        promoted.save()
        self.client.force_authenticate(promoted)

        actions = self.client.get(f"/api/cases/{case.pk}/").data["available_actions"]
        self.assertEqual(
            {a["reason"] for a in actions},
            {"This action cannot be taken by the person who created the case."},
        )

    def test_detail_shows_status_and_available_actions(self):
        case = advance(make_case(self.ops), ("submit", self.ops))

        as_ops = self.client.get(f"/api/cases/{case.pk}/").data
        self.assertEqual(as_ops["status"], "in_review")
        self.assertNotIn("history", as_ops)
        self.assertEqual(
            {a["action"]: a["allowed"] for a in as_ops["available_actions"]},
            {"approve": False, "request_changes": False, "reject": False},
        )

        self.client.force_authenticate(self.reviewer)
        as_reviewer = self.client.get(f"/api/cases/{case.pk}/").data
        self.assertTrue(all(a["allowed"] for a in as_reviewer["available_actions"]))

    def test_history_is_most_recent_first_and_paged(self):
        case = advance(
            make_case(self.ops),
            ("submit", self.ops),
            ("request_changes", self.reviewer, "Fix."),
            ("submit", self.ops),
        )

        first = self.client.get(f"/api/cases/{case.pk}/history/?page_size=3").data
        self.assertEqual(
            [(e["action"], e["to_status"]) for e in first["results"]],
            [("submit", "in_review"), ("request_changes", "open"), ("submit", "in_review")],
        )
        self.assertEqual(first["results"][1]["note"], "Fix.")
        self.assertEqual(first["results"][1]["actor"]["username"], "reviewer")

        rest = self.client.get(first["next"]).data
        self.assertEqual([e["action"] for e in rest["results"]], ["created"])
        self.assertIsNone(rest["next"])

    def test_oversized_input_is_refused(self):
        too_long = self.client.post("/api/cases/", {**CASE_FIELDS, "description": "x" * 10_001})
        self.assertEqual(too_long.status_code, 400)
        self.assertIn("description", too_long.data)

        case = advance(make_case(self.ops), ("submit", self.ops))
        self.client.force_authenticate(self.reviewer)
        long_note = self.client.post(
            f"/api/cases/{case.pk}/transitions/", {"action": "reject", "note": "x" * 2_001}
        )
        self.assertEqual(long_note.status_code, 400)

        huge = self.client.post("/api/cases/", {**CASE_FIELDS, "description": "x" * 300_000})
        self.assertEqual(huge.status_code, 413)
        self.assertEqual(Case.objects.count(), 1)

    def test_patch_edits_an_open_case_but_not_a_submitted_one(self):
        case = make_case(self.ops)

        ok = self.client.patch(f"/api/cases/{case.pk}/", {"title": "Edited"})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.data["title"], "Edited")

        advance(case, ("submit", self.ops))
        refused = self.client.patch(f"/api/cases/{case.pk}/", {"title": "Again"})
        self.assertEqual(refused.status_code, 409)
        self.assertEqual(refused.data["code"], "case_not_editable")

    def test_reviewer_cannot_patch_a_case(self):
        case = make_case(self.ops)
        self.client.force_authenticate(self.reviewer)
        response = self.client.patch(f"/api/cases/{case.pk}/", {"title": "By a reviewer"})

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["code"], "not_permitted")
        case.refresh_from_db()
        self.assertEqual(case.title, CASE_FIELDS["title"])

    def test_patch_rejects_invalid_data_and_changes_nothing(self):
        case = make_case(self.ops)
        response = self.client.patch(f"/api/cases/{case.pk}/", {"member_reference": "Jane Doe"})

        self.assertEqual(response.status_code, 400)
        self.assertIn("member_reference", response.data)
        case.refresh_from_db()
        self.assertEqual(case.member_reference, CASE_FIELDS["member_reference"])
        self.assertEqual(case.events.count(), 1)

    def test_patch_cannot_change_status(self):
        case = make_case(self.ops)
        response = self.client.patch(f"/api/cases/{case.pk}/", {"status": "completed"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "open")

    def test_create_is_409_when_the_workflow_has_no_initial_status(self):
        Status.objects.update(is_initial=False)
        workflow.reload()
        self.addCleanup(workflow.forget)

        response = self.client.post("/api/cases/", CASE_FIELDS)

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["code"], "workflow_not_configured")
        self.assertEqual(Case.objects.count(), 0)

    def test_a_request_with_an_unreadable_length_is_not_mistaken_for_oversized(self):
        response = self.client.get("/api/cases/", CONTENT_LENGTH="not-a-number")
        self.assertEqual(response.status_code, 200)

    def test_put_and_delete_are_not_offered(self):
        case = make_case(self.ops)
        self.assertEqual(self.client.put(f"/api/cases/{case.pk}/", CASE_FIELDS).status_code, 405)
        self.assertEqual(self.client.delete(f"/api/cases/{case.pk}/").status_code, 405)

    def test_missing_case_is_404(self):
        self.assertEqual(self.client.get("/api/cases/999/").status_code, 404)
        self.assertEqual(self.client.get("/api/cases/999/history/").status_code, 404)
        self.assertEqual(self.client.patch("/api/cases/999/", {"title": "x"}).status_code, 404)
        self.assertEqual(self.client.get("/api/cases/abc/").status_code, 404)
        self.assertEqual(
            self.client.post("/api/cases/999/transitions/", {"action": "submit"}).status_code, 404
        )


class TransitionApiTests(ApiTestCase):
    def test_full_workflow_over_http(self):
        case = make_case(self.ops)

        self.assertEqual(self.transition(case, "submit").data["status"], "in_review")
        approved = self.transition(case, "approve", "Meets criteria.", user=self.reviewer)
        self.assertEqual(approved.data["status"], "approved")
        completed = self.transition(case, "complete", user=self.ops)

        self.assertEqual(completed.status_code, 200)
        self.assertEqual(completed.data["status"], "completed")
        self.assertEqual(completed.data["available_actions"], [])
        history = self.client.get(f"/api/cases/{case.pk}/history/").data["results"]
        self.assertEqual(
            [(e["action"], e["actor"]["username"]) for e in history],
            [("complete", "ops"), ("approve", "reviewer"), ("submit", "ops"), ("created", "ops")],
        )

    def test_completing_an_unapproved_case_is_409(self):
        case = advance(make_case(self.ops), ("submit", self.ops))
        response = self.transition(case, "complete")

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["code"], "invalid_transition")
        case.refresh_from_db()
        self.assertEqual(case.status, "in_review")

    def test_review_decision_by_a_non_reviewer_is_403(self):
        case = advance(make_case(self.ops), ("submit", self.ops))
        response = self.transition(case, "approve")

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["code"], "not_permitted")

    def test_rejecting_without_a_note_is_400(self):
        case = advance(make_case(self.ops), ("submit", self.ops))
        response = self.transition(case, "reject", user=self.reviewer)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["code"], "note_required")

    def test_unknown_or_missing_action_is_400(self):
        case = make_case(self.ops)
        self.assertEqual(self.transition(case, "teleport").data["code"], "unknown_action")
        self.assertEqual(self.client.post(f"/api/cases/{case.pk}/transitions/", {}).status_code, 400)


class AuthenticationTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ops = make_user("ops")

    def test_requests_without_identity_are_refused(self):
        self.assertEqual(self.client.get("/api/cases/").status_code, 401)
        self.assertEqual(self.client.post("/api/cases/", CASE_FIELDS).status_code, 401)

    def test_demo_header_identifies_a_known_user(self):
        response = self.client.post("/api/cases/", CASE_FIELDS, headers={"X-Demo-User": "ops"})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["created_by"]["username"], "ops")

    def test_demo_header_with_an_unknown_or_inactive_user_is_refused(self):
        response = self.client.get("/api/cases/", headers={"X-Demo-User": "nobody"})
        self.assertEqual(response.status_code, 401)

        self.ops.is_active = False
        self.ops.save()
        response = self.client.get("/api/cases/", headers={"X-Demo-User": "ops"})
        self.assertEqual(response.status_code, 401)

    def test_demo_user_list_shows_each_users_role(self):
        make_user("reviewer", reviewer=True)
        users = self.client.get("/api/demo-users/").data
        self.assertEqual(
            {u["username"]: u["is_reviewer"] for u in users}, {"ops": False, "reviewer": True}
        )


class RateLimitTests(ApiTestCase):
    """The limit is switched off for the rest of the suite (settings.py), so
    it is switched on here, low enough to reach."""

    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)
        limit = mock.patch.dict(UserRateThrottle.THROTTLE_RATES, {"user": "3/min"})
        limit.start()
        self.addCleanup(limit.stop)

    def test_requests_over_the_limit_are_429_and_say_when_to_retry(self):
        responses = [self.client.get("/api/cases/") for _ in range(4)]

        self.assertEqual([r.status_code for r in responses], [200, 200, 200, 429])
        self.assertIn("Retry-After", responses[-1].headers)

    def test_the_limit_is_counted_per_user(self):
        for _ in range(3):
            self.client.get("/api/cases/")
        self.assertEqual(self.client.get("/api/cases/").status_code, 429)

        self.client.force_authenticate(self.reviewer)
        self.assertEqual(self.client.get("/api/cases/").status_code, 200)


class SetupTests(APITestCase):
    def test_admin_carries_the_demo_title_and_its_own_colours(self):
        response = self.client.get("/admin/login/")
        self.assertContains(response, "<title>Log in | Case Management Demo</title>", html=True)
        self.assertContains(response, "--secondary: #3730a3;")

    def test_health_needs_no_identity(self):
        response = self.client.get("/api/health/")
        self.assertEqual((response.status_code, response.data), (200, {"status": "ok"}))
