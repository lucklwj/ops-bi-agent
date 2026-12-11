"use client";

import { AlertTriangle } from "lucide-react";
import { Button } from "@/components/ui/button";

export default function AppError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <div className="mx-auto max-w-xl rounded-[var(--radius-card)] border border-line bg-surface p-8 text-center shadow-[var(--shadow-card)]">
      <AlertTriangle aria-hidden className="mx-auto mb-3 h-8 w-8 text-warning" />
      <h1 className="text-lg font-semibold">页面出错了</h1>
      <p className="mt-2 text-sm text-muted">
        这不是数据为空，而是页面渲染失败。可以重试；如果反复出现，请把这段文字发给开发。
      </p>
      <p className="mt-2 font-mono text-xs text-faint">{error.digest ?? error.message}</p>
      <Button className="mt-5" variant="primary" onClick={reset}>
        重试
      </Button>
    </div>
  );
}
