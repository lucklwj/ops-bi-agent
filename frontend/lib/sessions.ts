"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { listSessions } from "@/lib/api/client";
import type { SessionSummary } from "@/lib/api/types";

export const SESSIONS_CHANGED_EVENT = "bi:sessions-changed";

export function notifySessionsChanged() {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new Event(SESSIONS_CHANGED_EVENT));
}

export function sessionDate(value: string | null | undefined): Date | null {
  if (!value) return null;
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

function pad2(value: number): string {
  return String(value).padStart(2, "0");
}

export function formatSessionTimestamp(value: string | null | undefined): string {
  const date = sessionDate(value);
  if (!date) return "";
  const year = date.getFullYear();
  const currentYear = new Date().getFullYear();
  const datePart = `${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`;
  const timePart = `${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
  return year === currentYear ? `${datePart} ${timePart}` : `${year}-${datePart} ${timePart}`;
}

function startOfWeek(date: Date): Date {
  const result = new Date(date);
  result.setHours(0, 0, 0, 0);
  const day = result.getDay();
  const offset = day === 0 ? 6 : day - 1;
  result.setDate(result.getDate() - offset);
  return result;
}

export function groupSessions(
  sessions: SessionSummary[],
): Array<{ label: string; sessions: SessionSummary[] }> {
  const now = new Date();
  const today = new Date(now);
  today.setHours(0, 0, 0, 0);
  const week = startOfWeek(now);
  const groups: Record<string, SessionSummary[]> = {
    置顶: [],
    今天: [],
    本周: [],
    更早: [],
  };
  for (const session of sessions) {
    if (session.pinned_at) {
      groups.置顶.push(session);
      continue;
    }
    const date = sessionDate(session.last_activity_at ?? session.created_at);
    if (date && date >= today) groups.今天.push(session);
    else if (date && date >= week) groups.本周.push(session);
    else groups.更早.push(session);
  }
  return Object.entries(groups)
    .filter(([, items]) => items.length > 0)
    .map(([label, items]) => ({ label, sessions: items }));
}

export function useRecentSessions(limit = 30, enabled = true) {
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [loading, setLoading] = useState(enabled);
  const requestSeq = useRef(0);

  const refresh = useCallback(async () => {
    const seq = ++requestSeq.current;
    try {
      const payload = await listSessions(limit);
      // Rapid pin/delete actions can start overlapping list requests. Only the
      // newest response may win, otherwise a deleted session can be restored
      // by a response that started before the delete committed.
      if (seq !== requestSeq.current) return;
      setSessions(payload.sessions);
    } catch {
      // History is an affordance; a failure must never block the workspace.
    } finally {
      if (seq === requestSeq.current) setLoading(false);
    }
  }, [limit]);

  const removeSession = useCallback((sessionId: string) => {
    setSessions((current) => current.filter((session) => session.session_id !== sessionId));
  }, []);

  useEffect(() => {
    if (!enabled) {
      requestSeq.current += 1;
      setLoading(false);
      return;
    }
    setLoading(true);
    void refresh();
    const listener = () => void refresh();
    window.addEventListener(SESSIONS_CHANGED_EVENT, listener);
    window.addEventListener("focus", listener);
    return () => {
      window.removeEventListener(SESSIONS_CHANGED_EVENT, listener);
      window.removeEventListener("focus", listener);
    };
  }, [enabled, refresh]);

  return { sessions, loading, refresh, removeSession };
}
