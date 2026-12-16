"use client";

import { useEffect, useId, useRef } from "react";
import { X } from "lucide-react";
import type { SessionSummary } from "@/lib/api/types";
import { SessionSidebar } from "@/components/layout/session-sidebar";

export function SessionDrawer({
  open,
  onClose,
  sessions,
  loading,
  activeSessionId,
  onSessionDeleted,
}: {
  open: boolean;
  onClose: () => void;
  sessions: SessionSummary[];
  loading: boolean;
  activeSessionId?: string | null;
  onSessionDeleted?: (sessionId: string) => void;
}) {
  const ref = useRef<HTMLDialogElement | null>(null);
  const titleId = useId();

  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    if (open && !element.open) element.showModal();
    if (!open && element.open) element.close();
  }, [open]);

  return (
    <dialog
      ref={ref}
      onClose={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
      aria-labelledby={titleId}
      className={`m-0 h-full max-h-none w-[min(320px,88vw)] max-w-none flex-col rounded-r-2xl border-0 border-r border-line bg-sidebar p-0 text-ink shadow-[var(--shadow-float)] backdrop:bg-[var(--color-overlay)] ${
        open ? "flex" : ""
      }`}
    >
      <div className="flex items-center gap-3 border-b border-line px-4 py-3">
        <h2 id={titleId} className="text-[14px] font-semibold">
          最近对话
        </h2>
        <button
          type="button"
          onClick={onClose}
          aria-label="关闭最近对话"
          className="ml-auto grid h-9 w-9 place-items-center rounded-lg text-muted hover:bg-hover hover:text-ink"
        >
          <X aria-hidden className="h-4 w-4" />
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-hidden">
        <SessionSidebar
          sessions={sessions}
          loading={loading}
          activeSessionId={activeSessionId}
          onNavigate={onClose}
          onSessionDeleted={onSessionDeleted}
        />
      </div>
    </dialog>
  );
}
