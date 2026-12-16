import type { ReactNode } from "react";
import { Inbox } from "lucide-react";

export function EmptyState({
  title,
  description,
  icon,
  action,
}: {
  title: string;
  description?: ReactNode;
  icon?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="grid place-items-center px-4 py-12 text-center text-muted">
      <div>
        <div className="mx-auto mb-3 grid h-12 w-12 place-items-center rounded-[14px] bg-surface-muted text-faint">
          {icon ?? <Inbox aria-hidden className="h-5 w-5" />}
        </div>
        <p className="text-sm font-semibold text-ink">{title}</p>
        {description ? <div className="mt-1 text-[13px]">{description}</div> : null}
        {action ? <div className="mt-4 flex justify-center gap-2">{action}</div> : null}
      </div>
    </div>
  );
}
