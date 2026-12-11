import { AlertTriangle, RotateCw } from "lucide-react";
import { Button } from "@/components/ui/button";

export function ErrorState({
  title = "加载失败",
  message,
  onRetry,
}: {
  title?: string;
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div role="alert" className="grid place-items-center px-4 py-12 text-center">
      <div>
        <AlertTriangle aria-hidden className="mx-auto mb-3 h-7 w-7 text-warning" />
        <p className="text-sm font-semibold text-ink">{title}</p>
        <p className="mt-1 max-w-md text-[13px] text-muted">{message}</p>
        {onRetry ? (
          <Button className="mt-4" onClick={onRetry}>
            <RotateCw aria-hidden className="h-3.5 w-3.5" />
            重试
          </Button>
        ) : null}
      </div>
    </div>
  );
}
