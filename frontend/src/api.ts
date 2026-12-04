import type {
  CaseDetail,
  CaseEvent,
  CaseSummary,
  DemoUser,
  NewCase,
  Page,
  Status,
  Workflow,
} from "./types";

/** An error response from the API, with field errors when the input was invalid. */
export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly fields: Record<string, string[]> = {},
  ) {
    super(message);
  }
}

let actingAs = "";

/** The backend believes this header: there is no sign-in in this local build. */
export function setActingUser(username: string) {
  actingAs = username;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`/api${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(actingAs ? { "X-Demo-User": actingAs } : {}),
    },
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    if (body && typeof body.detail === "string") {
      throw new ApiError(body.detail, response.status);
    }
    if (body && typeof body === "object") {
      throw new ApiError("Please correct the highlighted fields.", response.status, body);
    }
    throw new ApiError(`Request failed (${response.status}).`, response.status);
  }
  return body as T;
}

function query(params: Record<string, string | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value) search.set(key, value);
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

/** The cursor from a page's `next` link, or undefined on the last page. Only
 * the cursor is kept, so requests stay relative to this origin. */
export function nextCursor(page: Page<unknown>): string | undefined {
  if (!page.next) return undefined;
  return new URL(page.next, window.location.origin).searchParams.get("cursor") ?? undefined;
}

export const api = {
  demoUsers: () => request<DemoUser[]>("/demo-users/"),

  /** The configured statuses, for labels and the status filter. */
  workflow: () => request<Workflow>("/workflow/"),

  /** A page of cases, newest first. Pass `cursor` to continue a listing. */
  listCases: (status: Status | "", cursor?: string) =>
    request<Page<CaseSummary>>(`/cases/${query({ status, cursor })}`),

  getCase: (id: number) => request<CaseDetail>(`/cases/${id}/`),

  /** A page of a case's events, most recent first. */
  history: (id: number, cursor?: string) =>
    request<Page<CaseEvent>>(`/cases/${id}/history/${query({ cursor })}`),

  createCase: (data: NewCase) =>
    request<CaseDetail>("/cases/", { method: "POST", body: JSON.stringify(data) }),

  transition: (id: number, action: string, note: string) =>
    request<CaseDetail>(`/cases/${id}/transitions/`, {
      method: "POST",
      body: JSON.stringify({ action, note }),
    }),
};
