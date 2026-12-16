"use client";

import Link from "next/link";
import { useId, useState } from "react";
import {
  EllipsisVertical,
  MessageSquare,
  PanelLeftClose,
  PanelLeftOpen,
  Pin,
  PinOff,
  Plus,
  Trash2,
} from "lucide-react";
import { ActionMenu } from "@/components/ui/action-menu";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { deleteSession, setSessionPinned } from "@/lib/api/client";
import { isAppError, normalizeError } from "@/lib/api/errors";
import { formatSessionTimestamp, groupSessions, notifySessionsChanged } from "@/lib/sessions";
import type { SessionSummary } from "@/lib/api/types";

export function SessionSidebar({
  sessions,
  loading,
  activeSessionId,
  collapsed = false,
  onToggle,
  onNavigate,
  onSessionDeleted,
}: {
  sessions: SessionSummary[];
  loading: boolean;
  activeSessionId?: string | null;
  collapsed?: boolean;
  onToggle?: () => void;
  onNavigate?: () => void;
  onSessionDeleted?: (sessionId: string) => void;
}) {
  const groups = groupSessions(sessions);
  const idPrefix = useId();
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<SessionSummary | null>(null);
  const [deleteError, setDeleteError] = useState("");
  const [feedback, setFeedback] = useState("");

  async function togglePin(session: SessionSummary) {
    if (pendingId) return;
    setPendingId(session.session_id);
    setFeedback("");
    try {
      await setSessionPinned(session.session_id, !session.pinned_at);
      notifySessionsChanged();
      setFeedback(session.pinned_at ? "已取消置顶" : "已置顶");
    } catch (error) {
      setFeedback(normalizeError(error).userMessage);
    } finally {
      setPendingId(null);
    }
  }

  async function confirmDelete() {
    if (!deleteTarget || pendingId) return;
    setPendingId(deleteTarget.session_id);
    setDeleteError("");
    try {
      await deleteSession(deleteTarget.session_id);
    } catch (error) {
      if (!(isAppError(error) && error.status === 404)) {
        setDeleteError(normalizeError(error).userMessage);
        setPendingId(null);
        return;
      }
    }
    const deletedId = deleteTarget.session_id;
    setDeleteTarget(null);
    setFeedback("已删除对话");
    notifySessionsChanged();
    onSessionDeleted?.(deletedId);
    setPendingId(null);
  }

  const toggle = onToggle ? (
    <button
      type="button"
      onClick={onToggle}
      aria-label={collapsed ? "展开侧边栏" : "折叠侧边栏"}
      title={collapsed ? "展开侧边栏" : "折叠侧边栏"}
      className="grid h-8 w-8 place-items-center rounded-lg text-muted transition-colors hover:bg-hover hover:text-ink"
    >
      {collapsed ? (
        <PanelLeftOpen aria-hidden className="h-4 w-4" />
      ) : (
        <PanelLeftClose aria-hidden className="h-4 w-4" />
      )}
    </button>
  ) : null;

  const newAnalysis = (
    <Link
      href="/workbench"
      onClick={onNavigate}
      aria-label="新建分析"
      title="新建分析"
      className={`flex min-h-9 items-center gap-2 rounded-[10px] border border-line bg-surface text-[13px] font-medium text-ink-soft transition-colors hover:border-line-strong hover:bg-hover hover:text-ink ${
        collapsed ? "justify-center px-0" : "px-3"
      }`}
    >
      <Plus aria-hidden className="h-4 w-4" />
      {collapsed ? null : "新建分析"}
    </Link>
  );

  if (collapsed) {
    return (
      <div className="flex h-full flex-col items-center gap-2 px-3 py-3">
        <div className="grid h-8 w-8 place-items-center rounded-lg text-muted">
          <MessageSquare aria-hidden className="h-4 w-4" />
        </div>
        {toggle}
        {newAnalysis}
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center gap-2 px-3 pt-3">
        <span className="text-[11px] font-medium tracking-[0.08em] text-faint uppercase">
          工作区
        </span>
        <div className="ml-auto">{toggle}</div>
      </div>
      <div className="px-3 pt-2">{newAnalysis}</div>
      <div className="mt-4 min-h-0 flex-1 overflow-y-auto px-2 pb-3">
        {loading && sessions.length === 0 ? (
          <div className="space-y-2 px-2" aria-busy="true" aria-label="正在加载最近对话">
            {[0, 1, 2, 3].map((index) => (
              <div key={index} className="h-8 animate-pulse rounded-lg bg-hover" />
            ))}
          </div>
        ) : groups.length === 0 ? (
          <p className="px-2 py-4 text-[12px] leading-relaxed text-faint">
            还没有对话。选一个数据源，问一个你关心的问题。
          </p>
        ) : (
          <div className="space-y-5">
            {groups.map((group) => (
              <section key={group.label} aria-label={`${group.label}的对话`}>
                <p className="px-2 pb-1.5 text-[11px] font-medium tracking-[0.08em] text-faint uppercase">
                  {group.label}
                </p>
                <ul className="space-y-0.5">
                  {group.sessions.map((session) => {
                    const active = session.session_id === activeSessionId;
                    const pending = pendingId === session.session_id;
                    const timestamp = formatSessionTimestamp(
                      session.last_activity_at ?? session.created_at,
                    );
                    const titleId = `${idPrefix}-session-title-${session.session_id}`;
                    const timeId = `${idPrefix}-session-time-${session.session_id}`;
                    return (
                      <li key={session.session_id}>
                        <div
                          className={`group flex items-center rounded-lg transition-colors ${
                            active ? "bg-hover" : "hover:bg-hover"
                          }`}
                        >
                          <Link
                            href={`/workbench?session=${encodeURIComponent(session.session_id)}`}
                            onClick={onNavigate}
                            aria-current={active ? "page" : undefined}
                            className={`flex min-h-8 min-w-0 flex-1 items-center gap-1.5 py-1.5 pl-2 text-[12.5px] transition-colors ${
                              active
                                ? "font-medium text-ink"
                                : "text-ink-soft hover:text-ink"
                            }`}
                            title={`${session.title} · 最后活跃 ${timestamp} · 会话 ${session.session_id.slice(-6)}`}
                          >
                            {session.pinned_at ? (
                              <Pin aria-hidden className="h-3 w-3 shrink-0 text-primary" />
                            ) : null}
                            <span id={titleId} className="min-w-0 flex-1 truncate">
                              {session.title}
                            </span>
                            <span id={timeId} className="shrink-0 text-[10.5px] text-faint">
                              {timestamp}
                            </span>
                          </Link>
                          <ActionMenu
                            label="更多操作"
                            describedBy={`${titleId} ${timeId}`}
                            triggerClassName="mr-0.5 shrink-0 opacity-100 md:opacity-0 md:group-hover:opacity-100 md:group-focus-within:opacity-100"
                            trigger={<EllipsisVertical aria-hidden className="h-4 w-4" />}
                            items={[
                              {
                                label: session.pinned_at ? "取消置顶" : "置顶",
                                icon: session.pinned_at ? (
                                  <PinOff aria-hidden className="h-3.5 w-3.5" />
                                ) : (
                                  <Pin aria-hidden className="h-3.5 w-3.5" />
                                ),
                                disabled: pending,
                                onSelect: () => void togglePin(session),
                              },
                              {
                                label: "删除",
                                icon: <Trash2 aria-hidden className="h-3.5 w-3.5" />,
                                tone: "danger",
                                disabled: pending,
                                onSelect: () => {
                                  setDeleteError("");
                                  setDeleteTarget(session);
                                },
                              },
                            ]}
                          />
                        </div>
                      </li>
                    );
                  })}
                </ul>
              </section>
            ))}
          </div>
        )}
      </div>
      {feedback ? (
        <p role="status" className="px-3 pb-2 text-[11px] text-muted">
          {feedback}
        </p>
      ) : null}

      <Dialog
        open={Boolean(deleteTarget)}
        onClose={() => {
          if (!pendingId) setDeleteTarget(null);
        }}
        title="删除这个对话？"
        footer={
          <>
            <Button
              variant="ghost"
              onClick={() => setDeleteTarget(null)}
              disabled={Boolean(pendingId)}
            >
              取消
            </Button>
            <Button
              variant="danger"
              onClick={() => void confirmDelete()}
              disabled={Boolean(pendingId)}
            >
              {pendingId ? "正在删除…" : "删除"}
            </Button>
          </>
        }
      >
        {deleteTarget ? (
          <div className="space-y-3">
            <p className="text-[13px] leading-relaxed text-ink-soft">
              将删除「{deleteTarget.title}」及其
              <span className="font-semibold"> {deleteTarget.turn_count} </span>
              轮分析记录，删除后无法恢复。
            </p>
            <p className="text-[11.5px] text-faint">
              最后活跃：
              {formatSessionTimestamp(deleteTarget.last_activity_at ?? deleteTarget.created_at)}
              <span className="ml-1.5">· 会话 {deleteTarget.session_id.slice(-6)}</span>
            </p>
            <p className="rounded-lg border border-line bg-surface-muted px-3 py-2 text-[12px] leading-relaxed text-muted">
              已固定到看板的卡片和已生成的报告不会受影响；上传数据也不会被删除。
            </p>
            {deleteError ? (
              <p role="alert" className="text-[12.5px] text-danger">
                {deleteError}
              </p>
            ) : null}
          </div>
        ) : null}
      </Dialog>
    </div>
  );
}
