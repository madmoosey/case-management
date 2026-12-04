"""Two people acting on the same case at the same moment.

Needs a database with real row locks, so it runs on PostgreSQL only. (SQLite
allows one writer at a time, which gives the same outcome by other means.)
"""

import threading
import time
from unittest import mock, skipUnless

from django.db import connection, connections
from django.test import TransactionTestCase

from cases import services
from cases.models import CaseEvent

from .helpers import advance, make_case, make_user


@skipUnless(connection.vendor == "postgresql", "requires row-level locking")
class ConcurrentTransitionTests(TransactionTestCase):
    # Keep the workflow rules that migrations created; this kind of test
    # otherwise empties every table when it finishes.
    serialized_rollback = True

    def test_simultaneous_approve_and_reject_cannot_both_succeed(self):
        ops = make_user("ops")
        reviewers = [make_user("rita", reviewer=True), make_user("raj", reviewer=True)]
        case = advance(make_case(ops), ("submit", ops))

        start = threading.Barrier(2)
        outcomes = {}
        real_create = CaseEvent.objects.create

        def slow_create(**kwargs):
            # Hold the transaction open long enough that, without the row
            # lock, the other thread would read the old status and proceed.
            time.sleep(0.3)
            return real_create(**kwargs)

        def act(action, reviewer):
            try:
                start.wait()
                services.apply_transition(
                    case_id=case.pk, action=action, actor=reviewer, note="Decision."
                )
                outcomes[action] = "ok"
            except services.InvalidTransition:
                outcomes[action] = "refused"
            finally:
                connections.close_all()

        with mock.patch.object(CaseEvent.objects, "create", side_effect=slow_create):
            threads = [
                threading.Thread(target=act, args=("approve", reviewers[0])),
                threading.Thread(target=act, args=("reject", reviewers[1])),
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

        self.assertEqual(sorted(outcomes.values()), ["ok", "refused"])
        case.refresh_from_db()
        winner = next(action for action, result in outcomes.items() if result == "ok")
        self.assertEqual(
            case.status, "approved" if winner == "approve" else "rejected"
        )
        # created, submit, and exactly one decision.
        self.assertEqual(case.events.count(), 3)
        self.assertEqual(case.events.last().to_status, case.status)

    def test_an_edit_racing_a_submit_never_lands_after_it(self):
        """Either the edit is recorded first and the edited case is submitted,
        or the submit wins and the edit is refused. A submitted case is never
        edited, so what is in review is what the reviewer will see."""
        ops = make_user("ops")
        case = make_case(ops)

        start = threading.Barrier(2)
        outcomes = {}
        real_create = CaseEvent.objects.create

        def slow_create(**kwargs):
            time.sleep(0.3)
            return real_create(**kwargs)

        def act(name, write):
            try:
                start.wait()
                write()
                outcomes[name] = "ok"
            except services.CaseNotEditable:
                outcomes[name] = "refused"
            finally:
                connections.close_all()

        def edit():
            services.update_case(case_id=case.pk, actor=ops, changes={"title": "Edited"})

        def submit():
            services.apply_transition(case_id=case.pk, action="submit", actor=ops)

        with mock.patch.object(CaseEvent.objects, "create", side_effect=slow_create):
            threads = [
                threading.Thread(target=act, args=("edit", edit)),
                threading.Thread(target=act, args=("submit", submit)),
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

        self.assertEqual(outcomes["submit"], "ok")
        case.refresh_from_db()
        self.assertEqual(case.status, "in_review")
        actions = list(case.events.values_list("action", flat=True))
        if outcomes["edit"] == "ok":
            self.assertEqual(actions, ["created", "updated", "submit"])
            self.assertEqual(case.title, "Edited")
        else:
            self.assertEqual(actions, ["created", "submit"])
            self.assertEqual(case.title, "MRI authorization")
