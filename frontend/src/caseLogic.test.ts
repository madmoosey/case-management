import { describe, expect, it } from "vitest";
import { canCreateCases, patchCaseList, statusBadge, statusLabel } from "./caseLogic";
import { DEFAULT_STATUS_BADGE, type CaseSummary } from "./types";

function summary(id: number, status = "open", title = `Case ${id}`): CaseSummary {
  return {
    id,
    reference: `CASE-${String(id).padStart(6, "0")}`,
    title,
    case_type: "appeal",
    priority: "routine",
    status,
    created_by: { id: 1, username: "olivia.ops", name: "Olivia Park" },
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

const ids = (cases: CaseSummary[]) => cases.map((c) => c.id);

describe("patchCaseList", () => {
  const listed = [summary(3), summary(2), summary(1)];

  it("replaces a listed case in place, keeping the order", () => {
    const patched = patchCaseList(listed, summary(2, "open", "Renamed"), "");

    expect(ids(patched)).toEqual([3, 2, 1]);
    expect(patched[1].title).toBe("Renamed");
  });

  it("puts a newly created case at the top", () => {
    expect(ids(patchCaseList(listed, summary(4), ""))).toEqual([4, 3, 2, 1]);
  });

  it("removes a case that has left the status being shown", () => {
    const patched = patchCaseList(listed, summary(2, "in_review"), "open");

    expect(ids(patched)).toEqual([3, 1]);
  });

  it("keeps a case that still matches the status being shown", () => {
    const patched = patchCaseList(listed, summary(2, "open", "Renamed"), "open");

    expect(ids(patched)).toEqual([3, 2, 1]);
  });

  it("does not add a new case that is outside the status being shown", () => {
    expect(ids(patchCaseList(listed, summary(4, "open"), "in_review"))).toEqual([3, 2, 1]);
  });

  it("adds a new case that matches the status being shown", () => {
    expect(ids(patchCaseList(listed, summary(4, "open"), "open"))).toEqual([4, 3, 2, 1]);
  });

  it("leaves the original list untouched", () => {
    patchCaseList(listed, summary(4), "");

    expect(ids(listed)).toEqual([3, 2, 1]);
  });
});

describe("statusLabel", () => {
  const statuses = [
    { code: "open", label: "Open" },
    { code: "client_notified", label: "Client notified" },
  ];

  it("uses the configured label, including for statuses added in the admin", () => {
    expect(statusLabel(statuses, "client_notified")).toBe("Client notified");
  });

  it("falls back to the code for a status it has not been told about", () => {
    expect(statusLabel(statuses, "on_hold")).toBe("on_hold");
    expect(statusLabel([], "open")).toBe("open");
  });
});

describe("statusBadge", () => {
  it("has a colour for each status of the default workflow", () => {
    const colours = ["open", "in_review", "approved", "rejected", "completed"].map(statusBadge);

    expect(new Set(colours).size).toBe(5);
    expect(colours).not.toContain(DEFAULT_STATUS_BADGE);
  });

  it("gives a status added in the admin the default colour", () => {
    expect(statusBadge("client_notified")).toBe(DEFAULT_STATUS_BADGE);
  });
});

describe("canCreateCases", () => {
  it("lets a non-reviewer create cases", () => {
    expect(canCreateCases({ is_reviewer: false })).toBe(true);
  });

  it("does not let a reviewer", () => {
    expect(canCreateCases({ is_reviewer: true })).toBe(false);
  });

  it("does not let anyone before a user is chosen", () => {
    expect(canCreateCases(undefined)).toBe(false);
  });
});
