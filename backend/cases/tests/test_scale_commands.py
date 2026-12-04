"""The scale-testing commands, run small.

`seed_bulk` writes cases and history without going through the service, and
`benchmark` produces the numbers quoted in SCALABILITY.md. Neither is run by
the application, so without these tests a change that breaks them goes
unnoticed until someone next measures.
"""

import re
from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from cases.models import Case, CaseEvent
from rules_engine import workflow

CASES = 60
HOT_HISTORY = 30


class ScaleCommandTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_bulk", cases=CASES, hot_history=HOT_HISTORY, stdout=StringIO())

    def tearDown(self):
        workflow.forget()

    def test_seed_bulk_adds_the_requested_cases_and_one_hot_case(self):
        generated = Case.objects.filter(title__startswith="Synthetic case")
        self.assertEqual(generated.count(), CASES)

        hot = Case.objects.get(title__startswith="Hot case")
        self.assertEqual(hot.events.count(), HOT_HISTORY + 1)  # plus "created"

    def test_bulk_cases_look_like_cases_the_workflow_produced(self):
        """Written directly, so nothing but this test holds them to the rules."""
        rules = workflow.current()
        for case in Case.objects.filter(title__startswith="Synthetic case"):
            events = list(case.events.all())
            with self.subTest(case=case.pk, status=case.status):
                self.assertIsNotNone(rules.status(case.status))
                self.assertEqual(events[0].action, "created")
                self.assertEqual(events[-1].to_status, case.status)
                for event in events[1:]:
                    transition = rules.find(event.from_status, event.action)
                    self.assertIsNotNone(transition, f"{event.action} from {event.from_status}")
                    self.assertEqual(transition.target, event.to_status)

    def test_bulk_review_decisions_are_made_by_reviewers(self):
        decisions = CaseEvent.objects.filter(action__in=["approve", "reject"])
        self.assertTrue(decisions.exists())
        self.assertFalse(decisions.filter(actor__is_reviewer=False).exists())

    def test_benchmark_measures_every_request_without_an_error(self):
        report = self.run_benchmark()

        # A request that fails is reported as "HTTP <status>" instead of timings.
        self.assertNotRegex(report, r"HTTP \d{3}")
        self.assertEqual(len(self.query_counts(report)), 14)

    def test_benchmark_reports_steady_state_query_counts(self):
        """Loading the workflow rules must not be charged to whichever request
        happens to use them first."""
        workflow.forget()
        counts = self.query_counts(self.run_benchmark())

        self.assertEqual(counts["GET  /cases/ (first page)"], 2)
        self.assertEqual(counts["GET  /cases/?status=in_review"], 2)
        self.assertEqual(counts["GET  /cases/{id}/ (typical)"], 2)
        self.assertEqual(counts["POST /cases/{id}/transitions/ (approve)"], 6)

    @staticmethod
    def run_benchmark() -> str:
        output = StringIO()
        call_command("benchmark", runs=1, stdout=output)
        return output.getvalue()

    @staticmethod
    def query_counts(report: str) -> dict[str, int]:
        """`{request label: queries}` from the benchmark's table."""
        rows = re.findall(r"^((?:GET|POST|PATCH) .+?)\s{2,}(\d+)\s", report, flags=re.MULTILINE)
        return {label.strip(): int(queries) for label, queries in rows}
