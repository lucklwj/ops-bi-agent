import { afterEach, describe, expect, it, vi } from "vitest";
import type { SessionSummary } from "@/lib/api/types";
import { formatSessionTimestamp, groupSessions } from "@/lib/sessions";

function session(
  id: string,
  lastActivityAt: string,
  pinnedAt: string | null = null,
): SessionSummary {
  return {
    session_id: id,
    title: id,
    dataset_id: "dataset",
    dataset_name: "Dataset",
    kind: "builtin",
    turn_count: 1,
    created_at: lastActivityAt,
    last_activity_at: lastActivityAt,
    pinned_at: pinnedAt,
  };
}

describe("groupSessions", () => {
  afterEach(() => vi.useRealTimers());

  it("groups conversations into today, this week and earlier", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-16T12:00:00"));
    const groups = groupSessions([
      session("today", "2026-12-16T09:00:00"),
      session("week", "2026-12-15T09:00:00"),
      session("earlier", "2026-12-01T09:00:00"),
    ]);
    expect(groups.map((group) => group.label)).toEqual(["今天", "本周", "更早"]);
    expect(groups[0].sessions.map((item) => item.session_id)).toEqual(["today"]);
    expect(groups[1].sessions.map((item) => item.session_id)).toEqual(["week"]);
    expect(groups[2].sessions.map((item) => item.session_id)).toEqual(["earlier"]);
  });

  it("keeps invalid dates in the earlier bucket", () => {
    const groups = groupSessions([session("invalid", "not-a-date")]);
    expect(groups).toHaveLength(1);
    expect(groups[0].label).toBe("更早");
  });

  it("formats a visible timestamp so same-title sessions stay distinguishable", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-16T12:00:00"));
    expect(formatSessionTimestamp(new Date(2026, 11, 15, 23, 49).toISOString())).toBe(
      "12-15 23:49",
    );
  });

  it("puts pinned conversations in their own group without duplicating dates", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-16T12:00:00"));
    const groups = groupSessions([
      session("today", "2026-12-16T09:00:00"),
      session("pinned", "2026-12-01T09:00:00", "2026-12-15T09:00:00"),
    ]);
    expect(groups.map((group) => group.label)).toEqual(["置顶", "今天"]);
    expect(groups[0].sessions.map((item) => item.session_id)).toEqual(["pinned"]);
    expect(groups[1].sessions.map((item) => item.session_id)).toEqual(["today"]);
  });
});
