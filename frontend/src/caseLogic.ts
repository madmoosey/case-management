/** Decisions the UI makes that do not need React or the network, kept apart
 * so they can be tested directly (see caseLogic.test.ts). */
import {
  DEFAULT_STATUS_BADGE,
  STATUS_BADGES,
  type CaseSummary,
  type Status,
  type Workflow,
} from "./types";

/** The case list after a write returned `updated`, without fetching it again.
 *
 * `filter` is the status the list is showing, or "" for all. A case that no
 * longer matches the filter leaves the list; a new one that matches goes on
 * top, where the newest-first order would put it. */
export function patchCaseList(
  existing: CaseSummary[],
  updated: CaseSummary,
  filter: Status | "",
): CaseSummary[] {
  const visible = !filter || updated.status === filter;
  const alreadyListed = existing.some((c) => c.id === updated.id);
  if (alreadyListed) {
    return visible
      ? existing.map((c) => (c.id === updated.id ? updated : c))
      : existing.filter((c) => c.id !== updated.id);
  }
  return visible ? [updated, ...existing] : existing;
}

/** A status's label, or its code if the status is not (or not yet) known. */
export function statusLabel(statuses: Workflow["statuses"], code: Status): string {
  return statuses.find((s) => s.code === code)?.label ?? code;
}

/** The badge colour for a status. Statuses added in the admin after this
 * build have no colour of their own and share the default. */
export function statusBadge(code: Status): string {
  return STATUS_BADGES[code] ?? DEFAULT_STATUS_BADGE;
}

/** Reviewers judge cases and do not raise them; the API refuses if they try. */
export function canCreateCases(user: { is_reviewer: boolean } | undefined): boolean {
  return user !== undefined && !user.is_reviewer;
}
