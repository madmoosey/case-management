"""Query budgets.

Each endpoint may run a fixed number of SQL statements, whatever the size of
the table or of the case's history. A change that adds a query per row, or a
re-read after a write, fails here instead of surfacing as slowness in
production.

Counts exclude authentication (the test client supplies the user directly)
and include the two statements that open and close the write transaction.
"""

from rest_framework.test import APITestCase

from cases.models import CaseEvent
from rules_engine import workflow

from .helpers import CASE_FIELDS, advance, make_case, make_user


class QueryBudgetTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ops = make_user("ops")
        cls.reviewer = make_user("reviewer", reviewer=True)
        # Enough rows that a per-row query would blow any budget below.
        cls.cases = [make_case(make_user(f"creator{n}")) for n in range(30)]
        cls.busy = cls.cases[0]
        CaseEvent.objects.bulk_create(
            CaseEvent(case=cls.busy, action="updated", from_status="open",
                      to_status="open", actor=cls.ops, note="Changed: title")
            for _ in range(120)
        )  # fmt: skip

    def setUp(self):
        self.client.force_authenticate(self.ops)
        # The workflow rules are held in memory and re-read on a timer (see
        # rules_engine/workflow.py). Reading them now keeps that occasional
        # re-read out of the budgets below, which are the steady-state cost.
        workflow.reload()

    def test_list_is_one_query(self):
        with self.assertNumQueries(1):
            response = self.client.get("/api/cases/")
        self.assertEqual(len(response.data["results"]), 25)

    def test_filtered_list_is_one_query(self):
        with self.assertNumQueries(1):
            self.client.get("/api/cases/?status=open")

    def test_detail_is_one_query(self):
        with self.assertNumQueries(1):
            self.client.get(f"/api/cases/{self.busy.pk}/")

    def test_detail_in_review_is_still_one_query(self):
        """Deciding which of the three review actions the caller may take
        costs nothing: the reviewer role is a column on the user."""
        case = advance(make_case(self.ops), ("submit", self.ops))
        with self.assertNumQueries(1):
            response = self.client.get(f"/api/cases/{case.pk}/")
        self.assertEqual(len(response.data["available_actions"]), 3)

    def test_history_page_is_one_query_however_long_the_history(self):
        with self.assertNumQueries(1):
            response = self.client.get(f"/api/cases/{self.busy.pk}/history/")
        self.assertEqual(len(response.data["results"]), 50)

    def test_create_is_two_writes(self):
        with self.assertNumQueries(4):  # begin, insert case, insert event, commit
            self.client.post("/api/cases/", CASE_FIELDS)

    def test_edit_is_one_read_and_two_writes(self):
        with self.assertNumQueries(5):  # begin, lock+read, update, insert event, commit
            self.client.patch(f"/api/cases/{self.busy.pk}/", {"title": "Edited"})

    def test_transition_is_one_read_and_two_writes(self):
        with self.assertNumQueries(5):  # begin, lock+read, update, insert event, commit
            response = self.client.post(
                f"/api/cases/{self.busy.pk}/transitions/", {"action": "submit"}
            )
        self.assertEqual(response.data["status"], "in_review")

    def test_review_decision_is_one_read_and_two_writes(self):
        """The reviewer check adds no query to the transition."""
        case = advance(make_case(self.ops), ("submit", self.ops))
        self.client.force_authenticate(self.reviewer)
        with self.assertNumQueries(5):
            response = self.client.post(
                f"/api/cases/{case.pk}/transitions/", {"action": "approve"}
            )
        self.assertEqual(response.data["status"], "approved")

    def test_reading_the_workflow_rules_costs_no_query(self):
        with self.assertNumQueries(0):
            self.client.get("/api/workflow/")

    def test_demo_user_list_is_one_query(self):
        with self.assertNumQueries(1):
            self.client.get("/api/demo-users/")
