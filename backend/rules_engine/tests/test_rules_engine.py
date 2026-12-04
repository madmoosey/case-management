"""The workflow is configured data: changing the rows changes what cases may
do, with no code change. Cases are driven through `cases.services`, the same
way the API drives them."""

import importlib
import os
import threading
from unittest import mock, skipUnless

import redis
from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from cases import services
from cases.tests.helpers import advance, make_case, make_user
from rules_engine import broadcast, workflow
from rules_engine.models import Status, Transition, WhoMayAct


class RulesTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ops = make_user("ops")
        cls.reviewer = make_user("reviewer", reviewer=True)

    def setUp(self):
        # Each test's rule changes are rolled back with its transaction, so
        # the in-memory copy must not outlive the test either.
        workflow.reload()
        self.addCleanup(workflow.forget)


class ConfiguredFlowTests(RulesTestCase):
    def test_a_new_step_can_be_added_without_code(self):
        """Insert a second review, by a reviewer, between approval and completion."""
        approved = Status.objects.get(code="approved")
        completed = Status.objects.get(code="completed")
        audited = Status.objects.create(code="audited", label="Audited", position=10)
        Transition.objects.filter(action="complete").update(source=audited)
        Transition.objects.create(
            action="audit", label="Audit", source=approved, target=audited,
            who_may_act=WhoMayAct.REVIEWERS, creator_excluded=True,
        )  # fmt: skip
        workflow.reload()

        auditor = make_user("auditor", reviewer=True)
        case = advance(make_case(self.ops), ("submit", self.ops), ("approve", self.reviewer))

        with self.assertRaises(services.InvalidTransition):
            services.apply_transition(case_id=case.pk, action="complete", actor=self.ops)
        with self.assertRaises(services.NotPermitted):
            services.apply_transition(case_id=case.pk, action="audit", actor=self.ops)

        case = advance(case, ("audit", auditor), ("complete", self.ops))
        self.assertEqual(case.status, completed.code)
        self.assertEqual(
            list(case.events.values_list("action", flat=True)),
            ["created", "submit", "approve", "audit", "complete"],
        )

    def test_a_removed_transition_is_refused(self):
        Transition.objects.filter(action="reject").delete()
        workflow.reload()
        case = advance(make_case(self.ops), ("submit", self.ops))

        with self.assertRaises(services.UnknownAction):
            services.apply_transition(
                case_id=case.pk, action="reject", actor=self.reviewer, note="No."
            )

    def test_the_same_action_may_leave_more_than_one_status(self):
        Transition.objects.create(
            action="reject", label="Reject", note_required=True,
            source=Status.objects.get(code="approved"),
            target=Status.objects.get(code="rejected"),
        )  # fmt: skip
        workflow.reload()
        case = advance(make_case(self.ops), ("submit", self.ops), ("approve", self.reviewer))

        case = advance(case, ("reject", self.ops, "Withdrawn by the provider."))
        self.assertEqual(case.status, "rejected")

        open_case = make_case(self.ops)
        with self.assertRaisesMessage(
            services.InvalidTransition,
            "Cannot reject: the case is open, not in review or approved.",
        ):
            services.apply_transition(
                case_id=open_case.pk, action="reject", actor=self.reviewer, note="No."
            )

    def test_who_may_take_an_action_is_configured(self):
        """Open `complete` to reviewers only, and `submit` to everyone."""
        Transition.objects.filter(action="complete").update(who_may_act=WhoMayAct.REVIEWERS)
        Transition.objects.filter(action="submit").update(who_may_act=WhoMayAct.ANYONE)
        workflow.reload()
        case = make_case(self.ops)

        case = advance(case, ("submit", self.reviewer))
        other_reviewer = make_user("other-reviewer", reviewer=True)
        case = advance(case, ("approve", other_reviewer))
        with self.assertRaises(services.NotPermitted):
            services.apply_transition(case_id=case.pk, action="complete", actor=self.ops)
        self.assertEqual(advance(case, ("complete", self.reviewer)).status, "completed")

    def test_new_cases_start_in_whichever_status_is_marked_initial(self):
        Status.objects.filter(code="open").update(is_initial=False)
        Status.objects.create(code="triage", label="Triage", is_initial=True)
        workflow.reload()

        self.assertEqual(make_case(self.ops).status, "triage")

    def test_cases_cannot_be_created_when_no_status_is_initial(self):
        Status.objects.update(is_initial=False)
        workflow.reload()

        with self.assertRaises(services.WorkflowNotConfigured):
            make_case(self.ops)

    def test_which_statuses_allow_editing_is_configured(self):
        Status.objects.filter(code="in_review").update(allows_editing=True)
        workflow.reload()
        case = advance(make_case(self.ops), ("submit", self.ops))

        services.update_case(case_id=case.pk, actor=self.ops, changes={"title": "Fixed"})
        case.refresh_from_db()
        self.assertEqual(case.title, "Fixed")


class RefreshTests(RulesTestCase):
    def test_rules_are_read_from_memory_between_refreshes(self):
        with self.assertNumQueries(0):
            for _ in range(5):
                workflow.current()

    def test_a_change_made_elsewhere_is_picked_up_after_the_refresh_interval(self):
        """Another server process saved the change, so nothing told this one."""
        Transition.objects.filter(action="reject").delete()
        self.assertEqual(len(workflow.current().transitions_named("reject")), 1)

        with override_settings(WORKFLOW_REFRESH_SECONDS=0):
            self.assertEqual(workflow.current().transitions_named("reject"), ())

    def test_the_process_that_saves_a_change_applies_it_at_once(self):
        with self.captureOnCommitCallbacks(execute=True):
            Status.objects.create(code="on_hold", label="On hold")

        self.assertIsNotNone(workflow.current().status("on_hold"))

    def test_loading_the_whole_workflow_is_two_queries(self):
        with self.assertNumQueries(2):
            workflow.load()


@override_settings(REDIS_URL="redis://redis.invalid:6379/0")
class BroadcastTests(RulesTestCase):
    """Redis itself is replaced by a stand-in, so these run anywhere."""

    def test_a_saved_change_is_announced_to_other_processes(self):
        with mock.patch.object(broadcast.redis.Redis, "from_url") as from_url:
            with self.captureOnCommitCallbacks(execute=True):
                Status.objects.create(code="on_hold", label="On hold")

        client = from_url.return_value.__enter__.return_value
        client.publish.assert_called_once_with(broadcast.CHANNEL, "changed")

    def test_nothing_is_announced_if_the_change_is_rolled_back(self):
        with mock.patch.object(broadcast.redis.Redis, "from_url") as from_url:
            Status.objects.create(code="on_hold", label="On hold")

        from_url.assert_not_called()

    def test_a_change_is_still_saved_and_applied_here_when_redis_is_down(self):
        down = broadcast.redis.ConnectionError("down")
        with mock.patch.object(broadcast.redis.Redis, "from_url", side_effect=down):
            with self.assertLogs("rules_engine.broadcast", level="WARNING"):
                with self.captureOnCommitCallbacks(execute=True):
                    Status.objects.create(code="on_hold", label="On hold")

        with mock.patch.object(broadcast, "listen_for_changes"):
            self.assertIsNotNone(workflow.current().status("on_hold"))

    def test_an_announcement_makes_a_listening_process_forget_its_copy(self):
        subscription = mock.MagicMock()
        subscription.__enter__.return_value = subscription
        subscription.listen.return_value = iter([{"type": "message", "data": b"changed"}])
        on_change = mock.Mock()

        with mock.patch.object(broadcast.redis.Redis, "from_url") as from_url:
            from_url.return_value.pubsub.return_value = subscription
            broadcast._listen(on_change)

        subscription.subscribe.assert_called_once_with(broadcast.CHANNEL)
        # Once on connecting, in case one was missed, and once for the message.
        self.assertEqual(on_change.call_count, 2)


@override_settings(REDIS_URL="redis://redis.invalid:6379/0")
class ListenerTests(SimpleTestCase):
    """Starting the listener thread and keeping it alive, with the thread and
    the connection replaced by stand-ins."""

    def setUp(self):
        self.addCleanup(setattr, broadcast, "_listening", False)

    def test_a_process_starts_one_listener_however_often_it_is_asked(self):
        with mock.patch.object(broadcast.threading, "Thread") as thread:
            for _ in range(3):
                broadcast.listen_for_changes(on_change=mock.Mock())

        thread.assert_called_once()
        thread.return_value.start.assert_called_once()
        self.assertTrue(thread.call_args.kwargs["daemon"])

    @override_settings(REDIS_URL=None)
    def test_no_listener_is_started_without_redis(self):
        with mock.patch.object(broadcast.threading, "Thread") as thread:
            broadcast.listen_for_changes(on_change=mock.Mock())

        thread.assert_not_called()

    def test_a_lost_connection_is_retried_after_a_pause(self):
        class TestOver(Exception):
            """Ends the otherwise endless retry loop."""

        attempts = [redis.ConnectionError("lost"), TestOver()]
        with (
            mock.patch.object(broadcast, "_listen", side_effect=attempts) as listen,
            mock.patch.object(broadcast.time, "sleep") as sleep,
            self.assertLogs("rules_engine.broadcast", level="WARNING"),
            self.assertRaises(TestOver),
        ):
            broadcast._listen_forever(mock.Mock())

        self.assertEqual(listen.call_count, 2)
        sleep.assert_called_once_with(broadcast.RECONNECT_SECONDS)


# Tests run with REDIS_URL switched off in settings; the address the stack was
# started with is still in the environment (docker-compose.yml sets it).
REAL_REDIS_URL = os.environ.get("REDIS_URL")


@skipUnless(REAL_REDIS_URL, "requires a running Redis (set REDIS_URL)")
class RealRedisTests(SimpleTestCase):
    """The one test that talks to an actual Redis: an announcement made on one
    connection reaches a listener on another."""

    def test_an_announcement_reaches_a_listener(self):
        class StopListening(Exception):
            pass

        connected = threading.Event()
        heard = threading.Event()

        def on_change():
            # Called once on connecting, then once per announcement.
            if not connected.is_set():
                connected.set()
                return
            heard.set()
            raise StopListening

        def listen():
            try:
                broadcast._listen(on_change)
            except StopListening:
                pass

        with override_settings(REDIS_URL=REAL_REDIS_URL):
            listener = threading.Thread(target=listen, daemon=True)
            listener.start()
            self.assertTrue(connected.wait(timeout=5), "the listener never connected")

            # Redis may take a moment to register the subscription, so
            # announce until it is heard rather than exactly once.
            for _ in range(40):
                broadcast.announce_change()
                if heard.wait(timeout=0.05):
                    break
            listener.join(timeout=5)

        self.assertTrue(heard.is_set(), "the announcement never arrived")
        self.assertFalse(listener.is_alive())


class DefaultWorkflowMigrationTests(TestCase):
    def test_it_does_not_overwrite_a_workflow_that_already_exists(self):
        """The migration fills an empty table only. Run again here, against the
        workflow the test database already has, it must change nothing."""
        migration = importlib.import_module("rules_engine.migrations.0002_default_workflow")
        Transition.objects.filter(action="reject").delete()
        before = (Status.objects.count(), Transition.objects.count())

        migration.create_default_workflow(apps, schema_editor=None)

        self.assertEqual((Status.objects.count(), Transition.objects.count()), before)


class ValidationTests(TestCase):
    def test_only_one_status_can_be_initial(self):
        with self.assertRaises(ValidationError):
            Status(code="triage", label="Triage", is_initial=True).full_clean()

    def test_codes_and_actions_must_be_plain_identifiers(self):
        with self.assertRaises(ValidationError):
            Status(code="On Hold", label="On hold").full_clean()

    def test_an_action_cannot_take_a_name_case_history_already_uses(self):
        open_status = Status.objects.get(code="open")
        transition = Transition(
            action="updated", label="Update", source=open_status, target=open_status
        )
        with self.assertRaises(ValidationError):
            transition.full_clean()

    def test_a_status_has_each_action_at_most_once(self):
        duplicate = Transition(
            action="submit", label="Submit again",
            source=Status.objects.get(code="open"),
            target=Status.objects.get(code="approved"),
        )  # fmt: skip
        with self.assertRaises(ValidationError):
            duplicate.full_clean()


class AdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser("admin", password="x")

    def setUp(self):
        self.client.force_login(self.admin)
        self.addCleanup(workflow.forget)

    def status_form(self, **fields):
        """A status admin form with no action rows, plus `fields`."""
        return {
            "position": 0,
            "transitions_out-TOTAL_FORMS": 0, "transitions_out-INITIAL_FORMS": 0,
            **fields,
        }  # fmt: skip

    def test_a_step_can_be_added_in_the_admin_and_then_used(self):
        """README.md's example: notify the client between approval and completion."""
        approved = Status.objects.get(code="approved")
        completed = Status.objects.get(code="completed")
        complete = Transition.objects.get(action="complete")

        with self.captureOnCommitCallbacks(execute=True):
            # 1. The new status, with the action that leaves it.
            added = self.client.post(
                "/admin/rules_engine/status/add/",
                self.status_form(**{
                    "code": "client_notified", "label": "Client notified", "position": 3,
                    "transitions_out-TOTAL_FORMS": 1,
                    "transitions_out-0-action": "complete",
                    "transitions_out-0-label": "Complete",
                    "transitions_out-0-target": completed.pk,
                    "transitions_out-0-who_may_act": WhoMayAct.ANYONE,
                    "transitions_out-0-position": 0,
                }),
            )  # fmt: skip
            self.assertEqual(added.status_code, 302, added.content[:3000])

            # 2. Approved's existing action, re-pointed at the new status.
            notified = Status.objects.get(code="client_notified")
            repointed = self.client.post(
                f"/admin/rules_engine/status/{approved.pk}/change/",
                self.status_form(**{
                    "label": "Approved", "position": 2,
                    "transitions_out-TOTAL_FORMS": 1, "transitions_out-INITIAL_FORMS": 1,
                    "transitions_out-0-id": complete.pk,
                    "transitions_out-0-source": approved.pk,
                    "transitions_out-0-action": "notify_client",
                    "transitions_out-0-label": "Notify client",
                    "transitions_out-0-target": notified.pk,
                    "transitions_out-0-who_may_act": WhoMayAct.ANYONE,
                    "transitions_out-0-position": 0,
                }),
            )  # fmt: skip
            self.assertEqual(repointed.status_code, 302, repointed.content[:3000])

        ops = make_user("ops")
        reviewer = make_user("reviewer", reviewer=True)
        case = advance(make_case(ops), ("submit", ops), ("approve", reviewer))
        with self.assertRaises(services.InvalidTransition):
            services.apply_transition(case_id=case.pk, action="complete", actor=ops)

        case = advance(case, ("notify_client", ops), ("complete", ops))
        self.assertEqual(case.status, "completed")
        self.assertEqual(
            list(case.events.values_list("to_status", flat=True)),
            ["open", "in_review", "approved", "client_notified", "completed"],
        )

    def test_a_second_initial_status_is_refused_with_an_explanation(self):
        in_review = Status.objects.get(code="in_review")
        response = self.client.post(
            f"/admin/rules_engine/status/{in_review.pk}/change/",
            self.status_form(label="In review", position=1, is_initial="on"),
        )

        self.assertContains(response, "Another status is already the initial one.")
        in_review.refresh_from_db()
        self.assertFalse(in_review.is_initial)

    def test_the_status_list_shows_where_each_status_leads(self):
        response = self.client.get("/admin/rules_engine/status/")

        self.assertContains(response, "Approved, Open, Rejected")
        self.assertContains(response, "(final)", count=2)

    def test_staff_need_permission_to_see_or_change_the_rules(self):
        staff = make_user("staff")
        staff.is_staff = True
        staff.save()
        self.client.force_login(staff)
        self.assertEqual(self.client.get("/admin/rules_engine/status/").status_code, 403)

        staff.user_permissions.add(Permission.objects.get(codename="view_status"))
        self.assertEqual(self.client.get("/admin/rules_engine/status/").status_code, 200)
        self.assertEqual(self.client.get("/admin/rules_engine/status/add/").status_code, 403)

    def test_a_user_can_be_made_a_reviewer_in_the_admin(self):
        user = make_user("soon-reviewer")
        url = f"/admin/accounts/user/{user.pk}/change/"
        self.assertContains(self.client.get(url), 'name="is_reviewer"')

        response = self.client.post(
            url,
            {
                "username": user.username, "is_active": "on", "is_reviewer": "on",
                "date_joined_0": "2026-01-01", "date_joined_1": "00:00:00",
            },
        )  # fmt: skip

        self.assertEqual(response.status_code, 302, response.content[:3000])
        user.refresh_from_db()
        self.assertTrue(user.is_reviewer)

    def test_statuses_cannot_be_deleted_or_recoded(self):
        open_status = Status.objects.get(code="open")
        url = f"/admin/rules_engine/status/{open_status.pk}/"

        self.assertEqual(self.client.post(f"{url}delete/", {"post": "yes"}).status_code, 403)
        self.client.post(
            f"{url}change/",
            {
                "code": "renamed", "label": "Open", "position": 0,
                "is_initial": "on", "allows_editing": "on",
                "transitions_out-TOTAL_FORMS": 0, "transitions_out-INITIAL_FORMS": 0,
            },
        )  # fmt: skip
        open_status.refresh_from_db()
        self.assertEqual(open_status.code, "open")

    def test_cases_are_still_read_only_in_the_admin(self):
        case = make_case(make_user("ops"))

        self.assertEqual(self.client.get("/admin/cases/case/add/").status_code, 403)
        response = self.client.post(
            f"/admin/cases/case/{case.pk}/change/", {"status": "completed"}
        )
        self.assertEqual(response.status_code, 403)
        case.refresh_from_db()
        self.assertEqual(case.status, "open")


class WorkflowEndpointTests(TestCase):
    def test_lists_statuses_in_display_order_and_every_transition(self):
        client = APIClient()
        client.force_authenticate(make_user("ops"))
        workflow.reload()
        self.addCleanup(workflow.forget)

        data = client.get("/api/workflow/").data

        self.assertEqual(
            [status["code"] for status in data["statuses"]],
            ["open", "in_review", "approved", "rejected", "completed"],
        )
        self.assertIn(
            {"action": "approve", "label": "Approve", "source": "in_review", "target": "approved"},
            data["transitions"],
        )

    def test_requires_an_identified_user(self):
        self.assertEqual(APIClient().get("/api/workflow/").status_code, 401)
