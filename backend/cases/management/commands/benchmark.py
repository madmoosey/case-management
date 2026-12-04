"""Measure every endpoint against whatever is in the database.

    python manage.py benchmark

For each request it reports the number of SQL queries, the median response
time over several runs, and the response size. Requests go through the full
Django stack (middleware, user lookup, serializers) in-process, so the
numbers exclude network and web-server time.
"""

import statistics
import time
from base64 import b64encode
from urllib.parse import quote, urlencode

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from cases.models import Case, CaseEvent
from rules_engine import workflow

NEW_CASE = {"title": "Benchmark case", "description": "x" * 200,
            "case_type": "appeal", "priority": "routine", "member_reference": "MBR-BENCH1"}


class Command(BaseCommand):
    help = "Report queries, latency and payload size per endpoint."

    def add_arguments(self, parser):
        parser.add_argument("--runs", type=int, default=15)

    def handle(self, *args, runs, **options):
        User = get_user_model()
        self.ops_user, _ = User.objects.get_or_create(username="bench.ops")
        User.objects.get_or_create(username="bench.reviewer", defaults={"is_reviewer": True})

        # Identify each client the way the UI does, with the demo header.
        self.ops = APIClient(SERVER_NAME="localhost", HTTP_X_DEMO_USER="bench.ops")
        self.reviewer = APIClient(SERVER_NAME="localhost", HTTP_X_DEMO_USER="bench.reviewer")
        self.runs = runs

        total = Case.objects.count()
        typical = Case.objects.filter(status="completed").order_by("id").values_list("id", flat=True)[total // 3]
        hot = Case.objects.filter(title__startswith="Hot case").values_list("id", flat=True).first()
        self.stdout.write(f"{total:,} cases, {CaseEvent.objects.count():,} events, {connection.vendor}\n")
        self.stdout.write(f"{'request':<46}{'queries':>8}{'median ms':>11}{'bytes':>10}")

        # Read the workflow rules into memory first, as a running server has,
        # so the occasional two-query re-read is not charged to one request.
        workflow.reload()
        self.requests(typical, hot, total)

    def measure(self, label, call, runs=None, setup=None):
        """`setup`, if given, runs before each call and its result is passed
        to `call`; its queries and time are not counted."""
        prepare = setup or (lambda: None)
        invoke = (lambda arg: call(arg)) if setup else (lambda arg: call())

        arg = prepare()
        with CaptureQueriesContext(connection) as queries:
            response = invoke(arg)
        count = len(queries)  # read now: the log is cleared by later requests
        if response.status_code >= 400:
            self.stdout.write(f"{label:<46}  HTTP {response.status_code}")
            return response
        times = []
        for _ in range(runs if runs is not None else self.runs):
            arg = prepare()
            start = time.perf_counter()
            invoke(arg)
            times.append((time.perf_counter() - start) * 1000)
        median = f"{statistics.median(times):.1f}" if times else "-"
        self.stdout.write(f"{label:<46}{count:>8}{median:>11}{len(response.content):>10,}")
        return response

    def fresh_case(self, status="open"):
        """A case to act on, created directly, outside the measurement."""
        case = Case.objects.create(**{**NEW_CASE, "status": status}, created_by=self.ops_user)
        CaseEvent.objects.create(case=case, action="created", to_status=status, actor=self.ops_user)
        return case.pk

    def requests(self, typical, hot, total):
        get, post = self.ops.get, self.ops.post

        self.measure("GET  /cases/ (first page)", lambda: get("/api/cases/"))
        self.measure("GET  /cases/?status=in_review", lambda: get("/api/cases/?status=in_review"))
        self.measure("GET  /cases/?status=open", lambda: get("/api/cases/?status=open"))
        self.deep_page(total)
        self.measure("GET  /cases/{id}/ (typical)", lambda: get(f"/api/cases/{typical}/"))
        if hot:
            self.measure("GET  /cases/{id}/ (5,000-event history)", lambda: get(f"/api/cases/{hot}/"))
        self.history(typical, hot)
        # Writes: one run each for the query count, then timed on fresh cases.
        self.measure("POST /cases/ (create)", lambda: post("/api/cases/", NEW_CASE))
        self.measure("PATCH /cases/{id}/ (edit)", setup=self.fresh_case,
                     call=lambda pk: self.ops.patch(f"/api/cases/{pk}/", {"title": "Edited"}))
        self.measure("POST /cases/{id}/transitions/ (submit)", setup=self.fresh_case,
                     call=lambda pk: post(f"/api/cases/{pk}/transitions/", {"action": "submit"}))
        self.measure("POST /cases/{id}/transitions/ (approve)",
                     setup=lambda: self.fresh_case("in_review"),
                     call=lambda pk: self.reviewer.post(
                         f"/api/cases/{pk}/transitions/", {"action": "approve"}))
        if hot:
            self.measure("PATCH /cases/{id}/ (5,000-event history)",
                         lambda: self.ops.patch(f"/api/cases/{hot}/", {"title": f"Hot case {time.time()}"}))

    def deep_page(self, total):
        # A cursor is "continue after this id"; build one that starts halfway
        # through the table to show depth does not change the cost.
        middle = Case.objects.order_by("id").values_list("id", flat=True)[total // 2]
        cursor = quote(b64encode(urlencode({"p": middle}).encode()).decode())
        self.measure("GET  /cases/?cursor=… (halfway in)",
                     lambda: self.ops.get(f"/api/cases/?cursor={cursor}"))
        self.measure("GET  /cases/?page_size=100 (largest page)",
                     lambda: self.ops.get("/api/cases/?page_size=100"))

    def history(self, typical, hot):
        self.measure("GET  /cases/{id}/history/ (typical)",
                     lambda: self.ops.get(f"/api/cases/{typical}/history/"))
        if hot:
            self.measure("GET  /cases/{id}/history/ (5,000 events)",
                         lambda: self.ops.get(f"/api/cases/{hot}/history/"))
