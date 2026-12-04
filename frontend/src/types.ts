/** A status code. The set of statuses is configured on the server (the
 * rules_engine admin), so it is not a fixed list here. */
export type Status = string;

/** The configured workflow, from `GET /workflow/`. */
export interface Workflow {
  statuses: { code: Status; label: string }[];
}

export interface User {
  id: number;
  username: string;
  name: string;
}

export interface DemoUser extends User {
  is_reviewer: boolean;
}

/** One page of a listing. There is no total: the API pages by cursor so that
 * every page costs the same however large the table is. */
export interface Page<T> {
  next: string | null;
  previous: string | null;
  results: T[];
}

/** A list row. Long text is only on the full case. */
export interface CaseSummary {
  id: number;
  reference: string;
  title: string;
  case_type: string;
  priority: string;
  status: Status;
  created_by: User;
  created_at: string;
  updated_at: string;
}

export interface AvailableAction {
  action: string;
  label: string;
  note_required: boolean;
  allowed: boolean;
  reason: string | null;
}

export interface CaseDetail extends CaseSummary {
  description: string;
  member_reference: string;
  available_actions: AvailableAction[];
}

export interface CaseEvent {
  id: number;
  action: string;
  from_status: Status | "";
  to_status: Status;
  actor: User;
  note: string;
  created_at: string;
}

export interface NewCase {
  title: string;
  description: string;
  case_type: string;
  priority: string;
  member_reference: string;
}

/** Bootstrap badge colour for the statuses of the default workflow. A status
 * added later in the admin gets `DEFAULT_STATUS_BADGE` until it is listed here. */
export const STATUS_BADGES: Record<Status, string> = {
  open: "text-bg-secondary",
  in_review: "text-bg-warning",
  approved: "text-bg-primary",
  rejected: "text-bg-danger",
  completed: "text-bg-success",
};

export const DEFAULT_STATUS_BADGE = "text-bg-info";

export const CASE_TYPE_LABELS: Record<string, string> = {
  prior_authorization: "Prior authorization",
  claim_review: "Claim review",
  appeal: "Appeal",
};
