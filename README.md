# Case Management

A small service for healthcare operations staff to create clinical cases, move
them through a review workflow, and see what has happened to each one.

- **Backend:** Python 3.14, Django 5.2.17, Django REST Framework, SQLite,
  and Redis (optional outside Docker)
- **Frontend:** React 19 + TypeScript (Vite), Bootstrap 5

This is a **local MVP**: one configuration, meant to run on your own machine.
There are no cloud dependencies, all data is synthetic, and there is no real
sign-in (see [Identity and roles](#identity-and-roles)), so do not expose it
on a network.

[SCALABILITY.md](SCALABILITY.md) reviews every endpoint and data model at a
million cases, with measurements before and after the changes it led to.

## Run it with Docker

```bash
docker compose up --build
```

Open http://localhost:8080. The backend migrates and seeds itself on start.

If you ran an earlier version of this project, wipe its database first with
`docker compose down -v`: the user model has since changed, and Django cannot
migrate an existing database across that.

| Service | What it is | Address |
| --- | --- | --- |
| `frontend` | nginx serving the built UI and forwarding `/api` to the backend | http://localhost:8080 |
| `backend` | Django | http://localhost:8001 (for curl and the admin) |
| `redis` | Announces workflow rule changes between server processes | not exposed |

```bash
docker compose run --rm backend python manage.py test
docker compose down       # stop; data is kept
docker compose down -v    # stop and wipe the database
```

Both ports are bound to `127.0.0.1` only.

### Admin

The Django admin is where the [workflow](#the-workflow) is configured and
where users are marked as reviewers. Seeding creates a superuser for it:

| | |
| --- | --- |
| Address | http://localhost:8001/admin/ |
| Username | `admin` |
| Password | `local-admin-only` |

The password is public on purpose: this build only listens on localhost. The
account does not appear in the UI's "Acting as" menu. Cases are read-only in
the admin; they only change by following the workflow.

## Run it without Docker

You need Python 3.14+ and Node 22+.

**Backend** (terminal 1):

```bash
cd backend
python3.14 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo        # 4 demo users, an admin, 12 cases across every status
python manage.py runserver 8001   # http://127.0.0.1:8001
```

**Frontend** (terminal 2):

```bash
cd frontend
npm install
npm run dev                       # http://127.0.0.1:8080
```

Open http://127.0.0.1:8080. The dev server proxies `/api` to Django on port 8001.
The admin is at http://127.0.0.1:8001/admin/, with the same
[sign-in](#admin) as under Docker.

Redis is not needed here. With one server process there is nobody to tell
about a rule change. To use it anyway, set `REDIS_URL` (for example
`redis://localhost:6379/0`) before starting the server.

**Tests:**

```bash
cd backend && python manage.py test      # 118 tests, about a second
cd frontend && npm run typecheck
cd frontend && npm test                  # 14 unit tests of the UI's logic
```

Every pull request runs all of this in GitHub Actions
(`.github/workflows/tests.yml`): the backend suite on SQLite and again on
PostgreSQL with Redis, then the frontend typecheck, unit tests and build.

Two tests need real row locks and are skipped on SQLite. If you have a local
PostgreSQL, setting `POSTGRES_HOST` (and `POSTGRES_DB`, `POSTGRES_USER`,
`POSTGRES_PASSWORD` as needed) runs everything against it. Along with
`REDIS_URL`, that is the only configuration there is; with nothing set, the
app uses SQLite and no Redis. Tests replace Redis with a stand-in, except
one that sends an announcement through a real Redis; it runs when `REDIS_URL`
is set, as it is under Docker, and is skipped otherwise.

## Demo walkthrough

There is no login screen. The "Acting as" menu in the header picks one of the
seeded users (see [Identity](#identity-and-roles) for why).

1. As **Olivia Park (operations)**, click **New case**, fill it in, create it.
   Try a name in the Member ID field to see validation. (Reviewers cannot
   create cases, so the button is hidden when acting as one.)
2. Click **Submit for review**. Approve is now visible but disabled: Olivia is
   not a reviewer.
3. Switch to **Rita Alvarez (reviewer)**. Click **Reject** with no note: refused.
   Add a note and **Approve**.
4. Click **Complete**. The history shows each step, who took it, and the note.

To see the rule that matters most refused at the API:

```bash
curl -s -X POST localhost:8001/api/cases/1/transitions/ \
  -H 'Content-Type: application/json' -H 'X-Demo-User: olivia.ops' \
  -d '{"action": "complete"}'
# 409 {"code":"invalid_transition","detail":"Cannot complete: the case is open, not approved."}
```

## The workflow

```
open ──submit──▶ in_review ──approve──▶ approved ──complete──▶ completed
  ▲                 │  │
  └─request_changes─┘  └──reject──▶ rejected
```

| Action | From → To | Who | Note |
| --- | --- | --- | --- |
| (create) | → open | anyone who is not a reviewer | |
| `submit` | open → in_review | anyone who is not a reviewer | optional |
| `approve` | in_review → approved | reviewer, not the case's creator | optional |
| `request_changes` | in_review → open | reviewer, not the case's creator | required |
| `reject` | in_review → rejected | reviewer, not the case's creator | required |
| `complete` | approved → completed | anyone | optional |

`completed` and `rejected` are final. The only route to `completed` passes
through `in_review` and `approved`, which is the brief's one stated rule.

This is the **default** workflow, created by a migration. It is stored as
rows, not code, and staff change it in the admin with no deploy:

- **Admin → Workflow rules → Statuses.** Open a status to edit the actions
  that leave it: where each leads, who may take it (anyone, reviewers only, or
  non-reviewers only), whether the
  case's creator is excluded, whether a note is required. A status with no
  actions is final. One status is marked initial (new cases start there), and
  each status says whether case details may be edited in it.
- A change is live on every server process within milliseconds: the process
  that saved it announces it over Redis and the others drop their in-memory
  copy of the rules. Without Redis (`REDIS_URL` unset, or Redis down) a change
  still saves and reaches the other processes within
  `WORKFLOW_REFRESH_SECONDS` (15 by default).
- Statuses cannot be deleted and their codes cannot be changed, because cases
  and history refer to them by code. To retire one, remove the actions that
  lead to it.
- The admin's own history records who changed which rule.

Cases themselves remain read-only in the admin.

### Example: adding a step

Suppose the client must be notified after approval and before a case is
completed. A step is a new status plus the action that leads into it, so this
takes two saves in the admin, under **Workflow rules → Statuses**:

```
before:  approved ──complete──▶ completed
after:   approved ──notify_client──▶ client_notified ──complete──▶ completed
```

1. **Add the new status.** Click **Add status**:

   | Field | Value |
   | --- | --- |
   | Code | `client_notified` (16 characters at most; cannot be changed later) |
   | Label | `Client notified` |
   | Position | `3` (display order only) |
   | Is initial, Allows editing | unticked |

   Under **Actions from this status**, add one row: action `complete`, label
   `Complete`, target **Completed**, who may act **Anyone**. Save.

2. **Re-point Approved.** Open **Approved** and edit its existing action row
   (do not delete it): action `notify_client`, label `Notify client`, target
   **Client notified**. Choose who may act and whether a note is required.
   Save.

The status list now shows Approved leading to Client notified, and Client
notified leading to Completed. What to expect:

- It applies at once, with no restart. Reload the UI once so the status
  filter picks up the new label.
- Cases already in Approved are affected: they now offer **Notify client**
  and must pass through the new step.
- Do the two saves in that order. Re-pointing Approved first would leave
  approved cases with no route to Completed until the new status has its
  `complete` action.
- The new status has a default badge colour in the UI until one is added in
  `frontend/src/types.ts`.
- To undo the step, point Approved's action back at Completed. The status
  cannot be deleted, but nothing can reach it any more.
- Taking the step only records that someone did. Having `notify_client`
  actually send something is a code change.

### Rules that are not configurable

Two rules are in code, not in the configurable workflow, and apply whatever
it says: reviewers cannot create or edit cases, and case history cannot be
edited.

## API

All endpoints are under `/api`. Case endpoints require an identified user.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/cases/?status=&cursor=&page_size=` | A page of cases, newest first. No total; follow `next` |
| `POST` | `/cases/` | Create a case (starts in the initial status). Not for reviewers |
| `GET` | `/cases/{id}/` | The case and `available_actions` for the caller |
| `PATCH` | `/cases/{id}/` | Edit details; only in statuses that allow editing. Not for reviewers |
| `POST` | `/cases/{id}/transitions/` | `{"action": "...", "note": "..."}` |
| `GET` | `/cases/{id}/history/?cursor=` | A page of the case's events, newest first |
| `GET` | `/workflow/` | The configured statuses and transitions |
| `GET` | `/demo-users/` | Users for the "acting as" picker |
| `GET` | `/health/` | Process is up and can reach its database |

Errors from workflow rules are `{"code": "...", "detail": "..."}`:

| Status | Meaning | Codes |
| --- | --- | --- |
| 400 | The request is wrong | `unknown_action`, `note_required`, field errors |
| 413 | Body over 256 KB | `request_too_large` |
| 429 | Too many requests | Per-user limit, default 600 a minute |
| 403 | This user may not do this | `not_permitted` |
| 409 | The case is in the wrong state | `invalid_transition`, `case_not_editable` |
| 409 | The workflow has no initial status, so cases cannot be created | `workflow_not_configured` |

## How the code is organised

```
backend/accounts/
  models.py          User: Django's user plus the is_reviewer flag
  admin.py           user admin, with the reviewer checkbox
backend/rules_engine/
  models.py          Status and Transition: the workflow, as rows
  workflow.py        how other code reads the rules; in-memory copy, timed refresh
  broadcast.py       announces rule changes to every process over Redis
  admin.py           where staff configure the flow
  views.py           GET /workflow/
  migrations/        0002 creates the default workflow
  tests/             configured flows, refresh and announcement, admin, GET /workflow/
backend/cases/
  models.py          Case, and CaseEvent (append-only history); indexes
  services.py        every write: create, edit, transition
  serializers.py     input validation and response shapes
  views.py           thin; call services, return the case
  pagination.py      cursor pagination for cases and history
  middleware.py      request size limit
  api_errors.py      rule violation → HTTP status
  authentication.py  who the caller is (a header, no password)
  tests/             test_workflow.py (default rules), test_api.py (HTTP contract),
                     test_performance.py (query budgets),
                     test_concurrency.py (parallel writes), test_seed.py,
                     test_scale_commands.py (seed_bulk and benchmark, run small)
  management/commands/  seed_demo, seed_bulk (scale data), benchmark
backend/config/
  settings.py        the one configuration
  urls.py            routes, and the admin's title
frontend/src/
  caseLogic.ts       the UI's decisions that need no React; caseLogic.test.ts
backend/templates/
  admin/base_site.html   the admin's colour theme
```

The boundary that matters: **views never change a case's status, services
always do.** A future caller that is not an HTTP request (a bulk import, a
scheduled job) gets the same rules by calling the same functions. The admin
edits the rules, never a case.

Dependencies point one way: `cases` uses `rules_engine` and `accounts`;
neither knows about cases.

## Decisions and trade-offs

**Status column plus an event table, not one or the other.** `Case.status`
makes "what state is this in?" and "list everything in review" trivial and
indexable. `CaseEvent` rows answer "how did it get here, and who did it?". The
cost is two things that must agree, so they are only ever written together in
one transaction (`services.py`), and tests check they stay in step, including
when the event write fails. Full event sourcing (status derived from events)
would remove the duplication but is more machinery than a first version needs.

**The workflow is rows in the database, edited in the admin.** Statuses and
transitions live in a dedicated `rules_engine` app, so changing the process
(adding a step, requiring a note, restricting an action by role) is a data
change, not a release. `cases` depends on `rules_engine`, never the reverse.
The costs, and how each is handled:

- *Speed.* The rules are needed on almost every request. Each process keeps
  an immutable copy in memory, so the request path pays no query, and no
  Redis call, for them and the query budgets are unchanged. A copy is
  re-read (two queries) when a change is announced or it is
  `WORKFLOW_REFRESH_SECONDS` old.
- *Freshness.* A small Redis service carries one message, "the rules
  changed", from the process that saved a change to all the others. Measured
  between two processes in the Docker stack, a change was being served by
  the other process 2-3 ms after it was saved; with Redis stopped, about 14
  seconds (the timed refresh). Redis holds no data, so losing it loses
  nothing: the database remains the only place the rules are stored.
- *Consistency.* A request takes one copy of the rules and uses it
  throughout, and still checks it against the case's status under the row
  lock, so a change mid-request cannot half-apply.
- *Safety.* Rules that were guaranteed by code are now guaranteed by whoever
  can edit them. "A case cannot be completed without approval" is true of the
  default workflow and tested against it, but an admin can configure a flow
  where it is not. Access to the rules admin should be granted accordingly.
- *Integrity.* The set of statuses is no longer fixed, so the database check
  constraint on `Case.status` is gone; the service layer, the only writer,
  keeps cases within the configured statuses.

**Transitions are one endpoint with an `action`, not `PATCH status`.** Users
do things ("approve"), they do not set states. This keeps per-action rules
(who, note required) attached to the action and makes it impossible to express
"set status to completed" in the API at all. `status` is read-only on every
serializer.

**Concurrency.** Each write locks the case row (`select_for_update`) and
checks the rules against the status it just read, so two people acting on the
same case at once cannot both succeed; the second gets a 409. A test runs an
approve and a reject in parallel on PostgreSQL to prove it. SQLite ignores row
locks but only allows one writer at a time, so the behaviour holds there too.
What this does not yet guard against is a user acting on a stale *screen*
(see next steps).

**Cost per request does not depend on data size.** Lists and history page by
cursor, with no count and no offset. History is a separate endpoint because
it is the one thing on a case that grows without bound. Each endpoint has a
query budget enforced by a test. The reasoning and the measurements are in
[SCALABILITY.md](SCALABILITY.md); the visible trade is that lists have no
total and no "jump to page N".

**History is append-only in application code.** `CaseEvent` refuses update and
delete at both instance and queryset level, cases cannot be deleted while
they have history (`PROTECT`), there is no DELETE endpoint, and cases and
their history are read-only in the admin. A superuser with database access
could still alter rows; real tamper-evidence needs database-level controls.

**Cases lock once submitted.** Each status says whether case details may be
edited in it. In the default workflow only `open` does, so what a reviewer
approved is what gets completed. "Request changes" sends a case back to
`open` for correction, and edits are recorded in history.


### Identity and roles

Every request has a real Django user, every event records its actor, and review decisions require
a user marked as a reviewer and a different person from the case's
creator. The role is a boolean column, `is_reviewer`, on a custom user model
(`accounts.User`), set in the admin. Every request already has its user
loaded, so checking the role costs no query. 

Reviewers judge cases and do not raise them: creating a case is refused for
a reviewer (403), and so is submitting one for review, so in the normal
course nobody reviews their own case. The create rule is in code; the submit
rule is part of the default workflow and can be changed in the admin. The
"not the case's creator" rule still matters for someone who created a case
and was made a reviewer afterwards.

There are two ways to be identified, for two audiences. The API and UI
believe an `X-Demo-User` header, with no password. The admin uses Django's
ordinary password sign-in, with the seeded [superuser](#admin).

### Assumptions

- One workflow for all case types (configurable, but shared). Types differ in label only.
- Only non-reviewers can create or edit cases; a reviewer who tries gets a 403.
- There is one role, reviewer. Everyone else is operations.
- Any operations user can see and act on any case. No assignment or teams.
- The person who creates a case may submit it, as may any other non-reviewer,
  and anyone may complete an approved case. Only the review decision needs a
  second person.
- Rejection is final. A wrongly rejected case is re-created, not reopened.
- Cases are never deleted.

## Not done, in priority order

1. **Stale-screen protection.** Have the client send the status it last saw
   with each transition and refuse on mismatch, so "approve" cannot land on a
   case that was edited and resubmitted since the reviewer loaded it.
2. **Idempotent creates**, so a retried `POST /cases/` cannot make a second
   case, and the other open items in [SCALABILITY.md](SCALABILITY.md).
3. **Editing in the UI.** `PATCH` exists and is tested but the interface does
   not expose it, so the request-changes loop is only half demonstrable there.
4. **Guard rails on the rules admin.** Nothing stops a flow being configured
   with an unreachable status or no route to a final one, and a rule change
   has no review step of its own. Validate the whole flow on save, and
   consider a draft-then-publish step.
5. **Search and assignment** ("my queue"), then per-type workflows if types
   turn out to need different steps. The rules tables would gain a case-type
   column; nothing else changes shape.
6. **Badge colours for new statuses.** A status added in the admin shows in
   the UI with a default colour until one is added in `frontend/src/types.ts`.
7. Frontend component tests (only the logic in `caseLogic.ts` is tested) and
   structured logging.