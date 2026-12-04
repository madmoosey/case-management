"""The demo data is what reviewers and new engineers see first, so it must
keep covering the whole workflow as the workflow changes."""

from collections import Counter
from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from cases.management.commands import seed_demo
from cases.models import Case, CaseEvent
from rules_engine import workflow


class SeedDemoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", stdout=StringIO())

    def test_every_status_has_at_least_two_cases(self):
        counts = Counter(Case.objects.values_list("status", flat=True))
        for status in workflow.current().statuses:
            with self.subTest(status=status.code):
                self.assertGreaterEqual(counts[status.code], 2)

    def test_every_workflow_action_appears_in_some_history(self):
        used = set(CaseEvent.objects.values_list("action", flat=True))
        actions = {transition.action for transition in workflow.current().transitions}
        self.assertLessEqual(actions, used)

    def test_every_case_status_matches_its_latest_event(self):
        for case in Case.objects.all():
            self.assertEqual(case.status, case.events.last().to_status)

    def test_first_case_is_open(self):
        """The README's example of a refused action targets case 1."""
        self.assertEqual(Case.objects.order_by("id").first().status, "open")

    def test_seeded_admin_can_sign_in_to_the_admin(self):
        """README.md gives these credentials for configuring the workflow."""
        signed_in = self.client.login(
            username=seed_demo.ADMIN_USERNAME, password=seed_demo.ADMIN_PASSWORD
        )
        self.assertTrue(signed_in)
        self.assertEqual(self.client.get("/admin/rules_engine/status/").status_code, 200)

    def test_seeded_admin_is_not_offered_in_the_acting_as_picker(self):
        usernames = [user["username"] for user in self.client.get("/api/demo-users/").data]
        self.assertNotIn(seed_demo.ADMIN_USERNAME, usernames)

    def test_running_again_adds_nothing(self):
        before = (Case.objects.count(), CaseEvent.objects.count())
        call_command("seed_demo", stdout=StringIO())
        self.assertEqual((Case.objects.count(), CaseEvent.objects.count()), before)
