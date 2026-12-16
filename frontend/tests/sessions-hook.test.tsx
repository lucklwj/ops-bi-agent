import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { SessionListPayload, SessionSummary } from "@/lib/api/types";
import { notifySessionsChanged, useRecentSessions } from "@/lib/sessions";
import { listSessions } from "@/lib/api/client";

vi.mock("@/lib/api/client", () => ({
  listSessions: vi.fn(),
}));

function session(id: string): SessionSummary {
  return {
    session_id: id,
    title: id,
    dataset_id: "dataset",
    dataset_name: "Dataset",
    kind: "builtin",
    turn_count: 1,
    created_at: "2026-12-16T09:00:00+00:00",
    last_activity_at: "2026-12-16T09:00:00+00:00",
    pinned_at: null,
  };
}

function deferred() {
  let resolve!: (value: SessionListPayload) => void;
  const promise = new Promise<SessionListPayload>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

describe("useRecentSessions", () => {
  beforeEach(() => {
    vi.mocked(listSessions).mockReset();
  });

  it("ignores an older list response that resolves after a newer one", async () => {
    const first = deferred();
    const second = deferred();
    vi.mocked(listSessions)
      .mockImplementationOnce(() => first.promise)
      .mockImplementationOnce(() => second.promise);

    const { result } = renderHook(() => useRecentSessions(30, true));
    await waitFor(() => expect(listSessions).toHaveBeenCalledTimes(1));

    act(() => notifySessionsChanged());
    await waitFor(() => expect(listSessions).toHaveBeenCalledTimes(2));

    await act(async () => {
      second.resolve({ sessions: [session("newest")] });
      await second.promise;
    });
    await waitFor(() =>
      expect(result.current.sessions.map((item) => item.session_id)).toEqual(["newest"]),
    );

    await act(async () => {
      first.resolve({ sessions: [session("deleted")] });
      await first.promise;
    });
    await waitFor(() =>
      expect(result.current.sessions.map((item) => item.session_id)).toEqual(["newest"]),
    );
  });

  it("can remove a deleted session without waiting for the network", async () => {
    vi.mocked(listSessions).mockResolvedValue({
      sessions: [session("deleted"), session("kept")],
    });
    const { result } = renderHook(() => useRecentSessions(30, true));
    await waitFor(() =>
      expect(result.current.sessions.map((item) => item.session_id)).toEqual(["deleted", "kept"]),
    );

    act(() => result.current.removeSession("deleted"));
    expect(result.current.sessions.map((item) => item.session_id)).toEqual(["kept"]);
  });
});
