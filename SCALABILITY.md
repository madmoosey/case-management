# Scalability review

A review of every endpoint and both data models for behaviour at high volume,
the changes made as a result, and what is still open. The aim was to make the
cost of each request independent of how much data exists, by design, before
any hardware is added.

## Result

Measured on PostgreSQL 16 holding **1,000,000 cases and 3,500,000 events**,
including one case with a 5,000-event history. Same data before and after.

| Request | Before | After |
| --- | --- | --- |
| List, first page | 315 ms | 4.3 ms |
| List, filtered by status | 117 to 137 ms | 3.9 ms |
| List, halfway through the table | 670 ms | 4.0 ms |
| Case detail, typical | 4.8 ms, 1.4 KB | 2.0 ms, 0.6 KB |
| Case detail, 5,000-event history | 140 ms, **1,050 KB** | 1.9 ms, 0.5 KB |
| History page, 5,000-event case | (part of detail) | 3.6 ms, 10 KB |
| Create | 12 queries, 7.7 ms | 5 queries, 2.4 ms |
| Edit | 14 queries, 7.9 ms | 6 queries, 2.8 ms |
| Transition (submit) | 13 queries, 7.5 ms | 6 queries, 2.8 ms |
| Transition (approve) | 11 queries, 6.5 ms | 6 queries, 2.6 ms |
| Edit, 5,000-event case | 144 ms, 1,050 KB | 2.7 ms, 0.5 KB |

Every read is now 2 queries (one of which identifies the user) and every
request stays in single-digit milliseconds whatever the table size or history
length. Before, list time grew with the table and detail time and size grew
with the history.

How to read these numbers: median of 15 runs, in-process through the full
Django stack. "After" is the current build: the workflow read from the
`rules_engine` tables and the reviewer role a column on the user. It was
re-measured after those changes, in Docker with 4 cores. "Before" is the
original measurement, on a 2-core machine, so compare the two columns for
order of magnitude and for query counts, not to the tenth of a millisecond.
"Before" was also measured on an earlier version that identified users by a
database-backed session, which cost one more query per request than the
current header lookup; that accounts for 1 of the queries saved on each row
and none of the large time differences. The numbers exclude
network and web-server time, and they are one client at a time. Query counts
include the user lookup and the statements that open and close a write
transaction. They show how cost scales with data; they are not a capacity
figure.

Reproduce with:

```bash
export POSTGRES_HOST=localhost POSTGRES_PASSWORD=...   # a local PostgreSQL
python manage.py migrate
python manage.py seed_bulk --cases 1000000    # about 4 minutes
python manage.py benchmark
```

Both commands also run on the default SQLite database, at smaller sizes.

## Findings and changes

### Data model

| # | Finding | Change |
| --- | --- | --- |
| 1 | **The list sorted the whole table on every request.** Ordering was by `created_at`, which had no index, so PostgreSQL scanned and sorted all million rows to return 25. | Order by `id` descending. Ids increase with creation time, so the result is the same, and it reads straight off the primary key. |
| 2 | **Filtering by status still sorted every matching row.** The single-column status index found the rows but could not order them. | One composite index, `(status, id DESC)`, replaces the status index. "Newest in status X" is now the first 25 entries of that index. |
| 3 | **A case's history was fetched via the foreign-key index and then sorted.** | One composite index, `(case, id)`, replaces the foreign-key index. A history page is read in order from the index. |
| 4 | **Free text was unbounded.** Description and notes had no length limit, so a single row or request could be arbitrarily large. | Description is capped at 10,000 characters and notes at 2,000, in the model and the API. |

Net index count is unchanged (two replaced, none added), so writes are no
more expensive. The plans were checked with `EXPLAIN ANALYZE`: all three hot
queries are index-only scans taking under 0.1 ms.

### Endpoints

| # | Endpoint | Finding | Change |
| --- | --- | --- | --- |
| 5 | `GET /cases/` | **Counted every matching row on each request** (`COUNT(*)`, 140 ms alone at this size) to report a total. | Cursor pagination: no count. |
| 6 | `GET /cases/` | **Deep pages got slower the deeper they were**, because page N reads and discards all rows before it. | Cursor pagination: a cursor means "continue after id X", so every page is one short index read. |
| 7 | `GET /cases/` | Returned each case's full description, and read every column of the creator including the password hash. | List rows carry only what a list shows, and only those columns are read. Response size roughly halved. |
| 8 | `GET /cases/` | An unrecognised `status` value was silently ignored, returning everything. | Now a 400. |
| 9 | `GET /cases/{id}/` | **Embedded the entire history.** A long-lived case returned a megabyte and took 140 ms, and so did every write to it, since writes returned the same body. | History is its own endpoint, `GET /cases/{id}/history/`, paged by cursor, newest first. Detail and write responses are now constant size. |
| 10 | `GET /cases/{id}/` | Looked up the caller's role once per available action (three queries for a case in review). | No lookup: the role is a column on the user the request already loaded. |
| 11 | All writes | **Read the case up to four times**: once to check it exists, once to lock it, then again with its history to build the response. | Read once, under the lock. The response is built from that same object. |
| 12 | All writes | Validation ran two hidden queries: one to confirm the creator exists, one to evaluate the status constraint in the database. | The creator check is skipped: the creator is the authenticated user. The status constraint no longer exists; statuses are configured rows (`rules_engine`), checked from memory by the service. |
| 13 | Transitions | The role lookup ran while holding the row lock. | No lookup at all now (see 10), so the lock covers only the check and two writes. |
| 14 | `GET /demo-users/` | One query per user for their role. | The role is now a column on the user (`is_reviewer`), so the list is one query and role checks elsewhere cost none. |
| 15 | All | No limit on request body size at the application. | Bodies over 256 KB are refused unread with a 413, at the app and at nginx. |
| 16 | All | Nothing stopped one client from flooding the API. | Per-user rate limit of 600 requests a minute. |

### Configurable workflow

The workflow moved from a table in code to rows edited in the admin
(`rules_engine`), and the reviewer role from a group to a column. Both were
reviewed for what they cost per request.

| # | Finding | Change |
| --- | --- | --- |
| 17 | **Rules in the database would add queries to nearly every request**: detail, transition, edit, create and the filtered list all consult them. | Each process holds an immutable copy in memory. Reading the rules costs no query and no network call. Loading them is two queries, whatever the number of cases. |
| 18 | **An in-memory copy goes stale** when another process changes the rules. A timer alone means choosing between slow propagation and frequent re-reads. | The process that saves a change announces it on a Redis channel; every process drops its copy on hearing it. Measured between two processes: 2 to 3 ms from save to being served. A 15-second timed re-read remains as the fallback, and is what applies if Redis is down (measured: about 14 seconds). |
| 19 | A Redis call on the request path would put a network round trip, and a new way to fail, on every request. | Redis is never called while serving a request. Announcements are sent after a rule change commits and received on a background thread. If Redis is unreachable the change still saves and a warning is logged. |
| 20 | **The reviewer check was a query** (group membership), on every case detail in review and every transition, and had to be moved ahead of the row lock to keep the lock short. | `is_reviewer` is a column on the user, which authentication has already loaded. Detail is one query in every status; a transition is five statements, none of them a role lookup. |
| 21 | The status check constraint on `Case.status` could not stay: the set of statuses is no longer fixed. | Removed. The service, the only writer, takes target statuses from the rules. Status codes cannot be changed or deleted, so existing rows never point at nothing. The `(status, id DESC)` index is unaffected. |

The rules tables hold a handful of rows and do not grow with cases, so they
need no indexes beyond their keys.

### Across requests

| # | Finding | Change |
| --- | --- | --- |
| 22 | No compression, and no caching of built frontend files. | nginx compresses JSON, JS and CSS, and marks hashed asset files as immutable. |
| 23 | The frontend fetched the list again after every write, and never loaded past the first page. | It patches the list from the write's response, and has "Load more" for cases and "Load older" for history. |



## Still open

Ordered by when they would start to matter.

1. **Rule changes are not atomic across processes.** For a few milliseconds
   after a change (up to 15 seconds without Redis) some processes apply the
   old rules and some the new. Each request is consistent with itself, and
   every transition is still checked under the row lock, but a strict
   "effective from this instant" would need a rules version checked inside
   the transaction.
2. **Retried creates can duplicate a case.** If a client retries a
   `POST /cases/` that actually succeeded, two cases result. An
   `Idempotency-Key` header stored with the case would prevent it.
   Transitions are already safe to retry: the second attempt gets a 409.
3. **Totals.** If a dashboard needs "cases per status", do not count on
   demand. Keep counters updated in the same transaction as each transition,
   or accept PostgreSQL's estimates.
4. **The events table only grows.** At hundreds of millions of rows,
   partition it by month so old partitions can be archived and indexes stay
   small. The append-only design makes this straightforward.