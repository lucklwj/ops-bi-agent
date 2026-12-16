"use client";

import { useEffect, useId, useRef, type ReactNode } from "react";
import { X } from "lucide-react";

/**
 * Native <dialog> gives modal focus trapping, Esc handling and focus return,
 * so we do not ship a custom a11y implementation.
 */
export function Dialog({
  open,
  onClose,
  title,
  children,
  footer,
  wide = false,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  children: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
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
      className={`m-auto max-h-[90vh] w-[calc(100%-2rem)] flex-col overflow-hidden rounded-2xl border border-line bg-surface p-0 text-ink shadow-[var(--shadow-float)] backdrop:bg-[var(--color-overlay)] ${open ? "flex" : ""} ${
        wide ? "max-w-4xl" : "max-w-lg"
      }`}
    >
      <div className="flex items-center gap-3 border-b border-line px-5 py-3">
        <h2 id={titleId} className="text-[15px] font-semibold">
          {title}
        </h2>
        <button
          type="button"
          onClick={onClose}
          aria-label="关闭弹窗"
          className="ml-auto grid h-9 w-9 place-items-center rounded-lg text-muted hover:bg-surface-muted hover:text-ink"
        >
          <X aria-hidden className="h-4 w-4" />
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-auto px-5 py-4">{children}</div>
      {footer ? (
        <div className="flex justify-end gap-2 border-t border-line bg-surface-muted px-5 py-3">
          {footer}
        </div>
      ) : null}
    </dialog>
  );
}
