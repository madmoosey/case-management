import {
  type FormEvent,
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import { api, ApiError, nextCursor, setActingUser } from "./api";
import { canCreateCases, patchCaseList, statusBadge, statusLabel } from "./caseLogic";
import {
  CASE_TYPE_LABELS,
  type CaseDetail,
  type CaseEvent,
  type CaseSummary,
  type DemoUser,
  type NewCase,
  type Status,
  type Workflow,
} from "./types";

const EMPTY_CASE: NewCase = {
  title: "",
  description: "",
  case_type: "prior_authorization",
  priority: "routine",
  member_reference: "",
};

/** The configured statuses, in display order. Empty until loaded. */
const StatusesContext = createContext<Workflow["statuses"]>([]);

/** A status's label, or its code if the status is not (or not yet) known. */
function useStatusLabel(): (code: Status) => string {
  const statuses = useContext(StatusesContext);
  return (code) => statusLabel(statuses, code);
}

const formatTime = (iso: string) =>
  new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

const message = (error: unknown) =>
  error instanceof Error ? error.message : "Something went wrong.";

export default function App() {
  const [users, setUsers] = useState<DemoUser[]>([]);
  // There is no sign-in: the acting user is picked from a menu.
  const [username, setUsername] = useState("");
  const [statuses, setStatuses] = useState<Workflow["statuses"]>([]);
  const [filter, setFilter] = useState<Status | "">("");
  const [cases, setCases] = useState<CaseSummary[]>([]);
  const [more, setMore] = useState<string | undefined>();
  const [loadingMore, setLoadingMore] = useState(false);
  const [selected, setSelected] = useState<CaseDetail | null>(null);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState("");

  const user = users.find((u) => u.username === username);

  const chooseUser = (name: string) => {
    setActingUser(name);
    setUsername(name);
    // The new user may be a reviewer, who cannot create cases.
    setCreating(false);
  };

  useEffect(() => {
    api
      .demoUsers()
      .then((list) => {
        setUsers(list);
        if (list.length > 0) chooseUser(list[0].username);
      })
      .catch((e) => setError(`Could not reach the API: ${message(e)}`));
  }, []);

  // The statuses are configured on the server, so they are fetched, once.
  useEffect(() => {
    if (!username || statuses.length > 0) return;
    api
      .workflow()
      .then((workflow) => setStatuses(workflow.statuses))
      .catch((e) => setError(message(e)));
  }, [username, statuses.length]);

  // First page of the list, whenever the user or the filter changes.
  useEffect(() => {
    if (!username) return;
    let current = true;
    api
      .listCases(filter)
      .then((page) => {
        if (!current) return;
        setCases(page.results);
        setMore(nextCursor(page));
      })
      .catch((e) => setError(message(e)));
    return () => {
      current = false;
    };
  }, [username, filter]);

  const loadMore = async () => {
    setLoadingMore(true);
    try {
      const page = await api.listCases(filter, more);
      setCases((existing) => [...existing, ...page.results]);
      setMore(nextCursor(page));
    } catch (e) {
      setError(message(e));
    } finally {
      setLoadingMore(false);
    }
  };

  const openCase = useCallback(async (id: number) => {
    try {
      setCreating(false);
      setSelected(await api.getCase(id));
    } catch (e) {
      setError(message(e));
    }
  }, []);

  // The actions offered on a case depend on who is looking at it, so the open
  // case is reloaded when the acting user changes.
  const selectedId = useRef<number | null>(null);
  selectedId.current = selected?.id ?? null;
  useEffect(() => {
    if (username && selectedId.current !== null) void openCase(selectedId.current);
  }, [username, openCase]);

  // After a write the API returns the case as it now is. The list is patched
  // from that response instead of being fetched again.
  const onChanged = (updated: CaseDetail) => {
    setSelected(updated);
    setCreating(false);
    setCases((existing) => patchCaseList(existing, updated, filter));
  };

  if (users.length === 0) {
    return (
      <main className="container py-5">
        <h1 className="h4">Case Management</h1>
        <p className="text-secondary">
          {error || "No users yet."} Run <code>python manage.py seed_demo</code> in the
          backend, then reload.
        </p>
      </main>
    );
  }

  return (
    <StatusesContext.Provider value={statuses}>
      <header className="navbar bg-body border-bottom px-3">
        <h1 className="navbar-brand h5 mb-0">Case Management</h1>
        <div className="d-flex align-items-center gap-2">
          <label className="text-secondary small text-nowrap" htmlFor="acting-as">
            Acting as
          </label>
          <select
            id="acting-as"
            className="form-select form-select-sm"
            value={username}
            onChange={(e) => chooseUser(e.target.value)}
          >
            {users.map((u) => (
              <option key={u.id} value={u.username}>
                {u.name} ({u.is_reviewer ? "reviewer" : "operations"})
              </option>
            ))}
          </select>
        </div>
      </header>

      <main className="container-fluid py-3">
        {error && (
          <div className="alert alert-danger alert-dismissible" role="alert">
            {error}
            <button
              type="button"
              className="btn-close"
              aria-label="Dismiss"
              onClick={() => setError("")}
            />
          </div>
        )}

        <div className="row g-3">
          <section className="col-lg-4">
            <div className="card">
              <div className="card-header d-flex gap-2 toolbar">
                <select
                  aria-label="Filter by status"
                  className="form-select form-select-sm"
                  value={filter}
                  onChange={(e) => setFilter(e.target.value)}
                >
                  <option value="">All statuses</option>
                  {statuses.map((status) => (
                    <option key={status.code} value={status.code}>
                      {status.label}
                    </option>
                  ))}
                </select>
                {/* Reviewers judge cases; the API refuses a case created by one. */}
                {canCreateCases(user) && (
                  <button
                    className="btn btn-primary btn-sm text-nowrap"
                    onClick={() => {
                      setCreating(true);
                      setSelected(null);
                    }}
                  >
                    New case
                  </button>
                )}
              </div>
              <div className="list-group list-group-flush case-list">
                {cases.length === 0 && (
                  <div className="list-group-item text-secondary">No cases.</div>
                )}
                {cases.map((c) => (
                  <button
                    key={c.id}
                    type="button"
                    className={`list-group-item list-group-item-action case-row ${
                      selected?.id === c.id ? "list-group-item-primary selected" : ""
                    }`}
                    aria-current={selected?.id === c.id}
                    onClick={() => void openCase(c.id)}
                  >
                    <div className="d-flex justify-content-between align-items-center">
                      <strong className="case-ref">{c.reference}</strong>
                      <StatusBadge status={c.status} />
                    </div>
                    <div>{c.title}</div>
                    <small className="opacity-75">
                      {CASE_TYPE_LABELS[c.case_type] ?? c.case_type}
                      {c.priority === "urgent" && " · Urgent"}
                    </small>
                  </button>
                ))}
                {more && (
                  <button
                    type="button"
                    className="list-group-item list-group-item-action text-center text-primary load-more"
                    disabled={loadingMore}
                    onClick={() => void loadMore()}
                  >
                    {loadingMore ? "Loading…" : "Load more"}
                  </button>
                )}
              </div>
            </div>
          </section>

          <section className="col-lg-8">
            <div className="card card-body detail">
              {creating && <CreateForm onCreated={onChanged} />}
              {!creating && selected && (
                <CaseView key={selected.id} data={selected} onChanged={onChanged} />
              )}
              {!creating && !selected && (
                <p className="text-secondary mb-0">
                  {user?.is_reviewer
                    ? `Select a case to review it. You are ${user.name}; switch user above to create one.`
                    : `Select a case, or create one. You are ${user?.name}; switch user above to act as a reviewer.`}
                </p>
              )}
            </div>
          </section>
        </div>
      </main>
    </StatusesContext.Provider>
  );
}

function StatusBadge({ status }: { status: Status }) {
  const label = useStatusLabel();
  return (
    <span className={`badge rounded-pill ${statusBadge(status)} status-${status}`}>
      {label(status)}
    </span>
  );
}

function CreateForm({ onCreated }: { onCreated: (created: CaseDetail) => void }) {
  const [form, setForm] = useState<NewCase>(EMPTY_CASE);
  const [fields, setFields] = useState<Record<string, string[]>>({});
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  const set = (name: keyof NewCase) => (e: { target: { value: string } }) =>
    setForm({ ...form, [name]: e.target.value });

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError("");
    setFields({});
    try {
      onCreated(await api.createCase(form));
    } catch (err) {
      setError(message(err));
      if (err instanceof ApiError) setFields(err.fields);
    } finally {
      setSaving(false);
    }
  };

  const invalid = (name: keyof NewCase) => (fields[name] ? " is-invalid" : "");
  const fieldError = (name: keyof NewCase) =>
    fields[name] && <div className="invalid-feedback field-error">{fields[name].join(" ")}</div>;

  return (
    <form onSubmit={submit} className="create-form" style={{ maxWidth: "36rem" }}>
      <h2 className="h5 mb-3">New case</h2>
      <div className="mb-3">
        <label className="form-label" htmlFor="title">
          Title
        </label>
        <input
          id="title"
          className={`form-control${invalid("title")}`}
          value={form.title}
          onChange={set("title")}
          maxLength={200}
          required
        />
        {fieldError("title")}
      </div>
      <div className="mb-3">
        <label className="form-label" htmlFor="member">
          Member ID
        </label>
        <input
          id="member"
          className={`form-control${invalid("member_reference")}`}
          value={form.member_reference}
          onChange={set("member_reference")}
          placeholder="MBR-100234"
          required
        />
        {fieldError("member_reference")}
        <div className="form-text">Internal ID only. Do not enter names or other identifiers.</div>
      </div>
      <div className="row g-3 mb-3">
        <div className="col-sm-6">
          <label className="form-label" htmlFor="type">
            Type
          </label>
          <select id="type" className="form-select" value={form.case_type} onChange={set("case_type")}>
            {Object.entries(CASE_TYPE_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </div>
        <div className="col-sm-6">
          <label className="form-label" htmlFor="priority">
            Priority
          </label>
          <select id="priority" className="form-select" value={form.priority} onChange={set("priority")}>
            <option value="routine">Routine</option>
            <option value="urgent">Urgent</option>
          </select>
        </div>
      </div>
      <div className="mb-3">
        <label className="form-label" htmlFor="description">
          Description
        </label>
        <textarea
          id="description"
          className={`form-control${invalid("description")}`}
          value={form.description}
          onChange={set("description")}
          rows={4}
          maxLength={10000}
        />
        {fieldError("description")}
      </div>
      {error && (
        <div className="alert alert-danger py-2" role="alert">
          {error}
        </div>
      )}
      <button className="btn btn-primary" disabled={saving}>
        Create case
      </button>
    </form>
  );
}

function CaseView({
  data,
  onChanged,
}: {
  data: CaseDetail;
  onChanged: (updated: CaseDetail) => void;
}) {
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const act = async (action: string) => {
    setBusy(true);
    setError("");
    try {
      onChanged(await api.transition(data.id, action, note));
      setNote("");
    } catch (err) {
      setError(message(err));
      // The case may have been moved by someone else; show its real state.
      if (err instanceof ApiError && err.status === 409) {
        onChanged(await api.getCase(data.id));
      }
    } finally {
      setBusy(false);
    }
  };

  const blocked = data.available_actions.find((a) => !a.allowed);

  return (
    <article>
      <h2 className="h4 d-flex align-items-center gap-2 mb-1">
        <span className="case-ref">{data.reference}</span> <StatusBadge status={data.status} />
      </h2>
      <p className="lead mb-3">{data.title}</p>
      <dl className="row mb-2">
        <dt className="col-sm-3 col-xl-2 text-secondary fw-normal">Type</dt>
        <dd className="col-sm-9 col-xl-10">{CASE_TYPE_LABELS[data.case_type] ?? data.case_type}</dd>
        <dt className="col-sm-3 col-xl-2 text-secondary fw-normal">Priority</dt>
        <dd className="col-sm-9 col-xl-10">{data.priority === "urgent" ? "Urgent" : "Routine"}</dd>
        <dt className="col-sm-3 col-xl-2 text-secondary fw-normal">Member ID</dt>
        <dd className="col-sm-9 col-xl-10">{data.member_reference}</dd>
        <dt className="col-sm-3 col-xl-2 text-secondary fw-normal">Created</dt>
        <dd className="col-sm-9 col-xl-10">
          {formatTime(data.created_at)} by {data.created_by.name}
        </dd>
      </dl>
      {data.description && <p>{data.description}</p>}

      <h3 className="h6 text-uppercase text-secondary mt-4">Next step</h3>
      {data.available_actions.length === 0 ? (
        <p className="text-secondary">This case is closed. No further actions.</p>
      ) : (
        <div className="actions" style={{ maxWidth: "36rem" }}>
          <label className="form-label" htmlFor="note">
            Note
          </label>
          <textarea
            id="note"
            className="form-control mb-2"
            value={note}
            onChange={(e) => setNote(e.target.value)}
            rows={2}
            maxLength={2000}
            placeholder={
              data.available_actions.some((a) => a.note_required)
                ? "Required when rejecting or requesting changes"
                : "Optional"
            }
          />
          <div className="d-flex flex-wrap gap-2">
            {data.available_actions.map((a) => (
              <button
                key={a.action}
                className={`btn ${a.action === "reject" ? "btn-outline-danger" : "btn-primary"}`}
                disabled={busy || !a.allowed}
                onClick={() => void act(a.action)}
              >
                {a.label}
              </button>
            ))}
          </div>
          {blocked && <p className="form-text blocked-reason">{blocked.reason}</p>}
          {error && (
            <div className="alert alert-danger py-2 mt-2 field-error" role="alert">
              {error}
            </div>
          )}
        </div>
      )}

      <h3 className="h6 text-uppercase text-secondary mt-4">History</h3>
      {/* Reloads when the case changes: every write updates `updated_at`. */}
      <History caseId={data.id} version={data.updated_at} />
    </article>
  );
}

/** A case's events, most recent first, fetched a page at a time. */
function History({ caseId, version }: { caseId: number; version: string }) {
  const statusLabel = useStatusLabel();
  const [events, setEvents] = useState<CaseEvent[]>([]);
  const [more, setMore] = useState<string | undefined>();
  const [error, setError] = useState("");

  useEffect(() => {
    let current = true;
    api
      .history(caseId)
      .then((page) => {
        if (!current) return;
        setEvents(page.results);
        setMore(nextCursor(page));
      })
      .catch((e) => setError(message(e)));
    return () => {
      current = false;
    };
  }, [caseId, version]);

  const loadOlder = async () => {
    try {
      const page = await api.history(caseId, more);
      setEvents((existing) => [...existing, ...page.results]);
      setMore(nextCursor(page));
    } catch (e) {
      setError(message(e));
    }
  };

  if (error) return <p className="text-danger">{error}</p>;

  return (
    <ol className="list-group list-group-flush history">
      {events.map((event) => (
        <li key={event.id} className="list-group-item px-0">
          <div className="row g-1">
            <div className="col-md-3 text-secondary small">{formatTime(event.created_at)}</div>
            <div className="col-md-9">
              <strong>{event.actor.name}</strong>{" "}
              {event.action === "created" && "created the case"}
              {event.action === "updated" && "edited the case"}
              {event.from_status && event.from_status !== event.to_status && (
                <>
                  moved it from {statusLabel(event.from_status)} to{" "}
                  {statusLabel(event.to_status)}
                </>
              )}
              {event.note && <div className="fst-italic text-secondary">{event.note}</div>}
            </div>
          </div>
        </li>
      ))}
      {more && (
        <li className="list-group-item px-0">
          <button className="btn btn-link btn-sm p-0 load-older" onClick={() => void loadOlder()}>
            Load older
          </button>
        </li>
      )}
    </ol>
  );
}
