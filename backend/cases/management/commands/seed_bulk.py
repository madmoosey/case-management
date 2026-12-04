"""Generate a large synthetic dataset for scale testing.

    python manage.py seed_bulk --cases 1000000

Rows are inserted in bulk, bypassing the workflow service for speed, but each
case gets the event history its status implies. The paths below are those of
the default workflow (rules_engine/migrations/0002_default_workflow.py). One "hot" case is given a
very long history to exercise the worst case for history reads.
"""

import itertools
import random

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import connection

from cases.models import Case, CaseEvent

# status -> (share of cases, the events after "created" that lead to it)
PATHS = {
    "completed": (0.70, [("submit", "open", "in_review"), ("approve", "in_review", "approved"), ("complete", "approved", "completed")]),
    "rejected": (0.10, [("submit", "open", "in_review"), ("reject", "in_review", "rejected")]),
    "in_review": (0.10, [("submit", "open", "in_review")]),
    "approved": (0.05, [("submit", "open", "in_review"), ("approve", "in_review", "approved")]),
    "open": (0.05, []),
}
BATCH = 5000


class Command(BaseCommand):
    help = "Bulk-create synthetic cases with histories, for scale testing."

    def add_arguments(self, parser):
        parser.add_argument("--cases", type=int, default=100_000)
        parser.add_argument("--hot-history", type=int, default=5000,
                            help="Events on one deliberately long-lived case.")

    def handle(self, *args, cases, hot_history, **options):
        User = get_user_model()
        if not User.objects.filter(username="olivia.ops").exists():
            call_command("seed_demo", stdout=self.stdout)
        ops = list(User.objects.filter(username__endswith=".ops"))
        reviewers = list(User.objects.filter(username__endswith=".reviewer"))

        rng = random.Random(42)
        statuses = rng.choices(list(PATHS), weights=[share for share, _ in PATHS.values()], k=cases)
        types, priorities = Case.CaseType.values, Case.Priority.values

        done = 0
        for chunk in itertools.batched(statuses, BATCH):
            created = Case.objects.bulk_create(
                Case(
                    title=f"Synthetic case {done + i}",
                    description="Generated for scale testing. " * 8,
                    case_type=rng.choice(types),
                    priority=rng.choice(priorities),
                    member_reference=f"MBR-{rng.randrange(10**6):06d}",
                    status=status,
                    created_by=rng.choice(ops),
                )
                for i, status in enumerate(chunk)
            )
            events = []
            for case in created:
                events.append(CaseEvent(case=case, action="created", to_status="open", actor=case.created_by))
                for action, source, target in PATHS[case.status][1]:
                    actor = rng.choice(reviewers) if action in ("approve", "reject") else case.created_by
                    events.append(CaseEvent(case=case, action=action, from_status=source, to_status=target, actor=actor))
            CaseEvent.objects.bulk_create(events)
            done += len(created)
            if done % 100_000 == 0 or done == cases:
                self.stdout.write(f"  {done:,} cases")

        # One open case that has been edited over and over.
        hot = Case.objects.create(
            title="Hot case with a very long history", case_type=types[0],
            member_reference="MBR-HOT001", status="open", created_by=ops[0],
        )
        CaseEvent.objects.bulk_create(
            [CaseEvent(case=hot, action="created", to_status="open", actor=ops[0])]
            + [
                CaseEvent(case=hot, action="updated", from_status="open", to_status="open",
                          actor=ops[i % len(ops)], note="Changed: description")
                for i in range(hot_history)
            ],
            batch_size=BATCH,
        )

        if connection.vendor == "postgresql":
            # Spread creation times over two years, in id order, and refresh
            # planner statistics so query plans reflect the new size.
            with connection.cursor() as cursor:
                cursor.execute("SELECT max(id) FROM cases_case")
                top = cursor.fetchone()[0]
                cursor.execute(
                    "UPDATE cases_case SET created_at = now() - (%s - id) * interval '63 seconds', "
                    "updated_at = now() - (%s - id) * interval '63 seconds'", [top, top])
                cursor.execute("ANALYZE")

        self.stdout.write(self.style.SUCCESS(
            f"Created {cases:,} cases, {CaseEvent.objects.count():,} events in total. "
            f"Hot case id: {hot.pk}"))
