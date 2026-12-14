"use client";

import { useEffect, useState } from "react";
import { Activity, AlertTriangle, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { getInspection, refreshInspection } from "@/lib/api/client";
import { normalizeError } from "@/lib/api/errors";
import type { InspectionPayload } from "@/lib/api/types";

export function InspectionPanel({
  datasetId,
  onAsk,
  onShowProfile,
}: {
  datasetId: string;
  onAsk: (question: string, spec: Record<string, unknown>) => void;
  onShowProfile: (field: string) => void;
}) {
  const [payload, setPayload] = useState<InspectionPayload | null>(null);
  const [error, setError] = useState("");
  const [refreshing, setRefreshing] = useState(false);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    setPayload(null);
    setError("");
    const load = async () => {
      try {
        const next = await getInspection(datasetId);
        if (cancelled) return;
        setPayload(next);
        if (next.status === "pending" || next.status === "running") {
          timer = setTimeout(load, 1500);
        }
      } catch (err) {
        if (!cancelled) setError(normalizeError(err).userMessage);
      }
    };
    void load();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [datasetId]);

  async function refresh() {
    setRefreshing(true);
    setError("");
    try {
      setPayload(await refreshInspection(datasetId));
    } catch (err) {
      setError(normalizeError(err).userMessage);
    } finally {
      setRefreshing(false);
    }
  }

  const loading = !payload && !error;
  const findings = payload?.findings ?? [];
  return (
    <div className="space-y-2 px-4 pb-4">
      <div className="flex items-center justify-between gap-2">
        <span className="flex items-center gap-1.5 text-[12px] font-semibold text-muted">
          <Activity aria-hidden className="h-3.5 w-3.5" />
          数据体检
        </span>
        <Button variant="ghost" disabled={refreshing} onClick={() => void refresh()} aria-label="重新巡检">
          <RefreshCw aria-hidden className={`h-3 w-3 ${refreshing ? "animate-spin" : ""}`} />
          重跑
        </Button>
      </div>
      {loading || payload?.status === "pending" || payload?.status === "running" ? (
        <p className="text-[12px] text-muted">正在扫描时间序列、缺失字段和头部集中度…</p>
      ) : error || payload?.status === "error" ? (
        <div role="alert" className="rounded-lg bg-warning-soft px-3 py-2 text-[12px] text-warning">
          {error || payload?.error || "巡检失败，可点击重跑"}
        </div>
      ) : findings.length === 0 ? (
        <p className="text-[12px] text-muted">未发现明显异常。</p>
      ) : (
        <div className="space-y-2">
          {findings.map((finding) => (
            <div key={finding.id} className="rounded-lg border border-line bg-surface-muted p-2.5">
              <div className="flex items-start gap-1.5">
                {finding.severity === "warning" ? (
                  <AlertTriangle aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warning" />
                ) : (
                  <Activity aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" />
                )}
                <div className="min-w-0 flex-1">
                  <p className="text-[12px] font-semibold">{finding.title}</p>
                  <p className="mt-0.5 text-[11.5px] leading-relaxed text-muted">{finding.detail}</p>
                  {finding.action.type === "run_spec" && finding.action.spec ? (
                    <Button
                      variant="ghost"
                      className="mt-1 px-0 text-[11.5px]"
                      onClick={() =>
                        onAsk(
                          finding.action.question || finding.title,
                          finding.action.spec as Record<string, unknown>,
                        )
                      }
                    >
                      {finding.action.title || "查看详情"}
                    </Button>
                  ) : finding.action.type === "show_profile" && finding.action.field ? (
                    <Button
                      variant="ghost"
                      className="mt-1 px-0 text-[11.5px]"
                      onClick={() => onShowProfile(finding.action.field as string)}
                    >
                      {finding.action.title || "查看字段概览"}
                    </Button>
                  ) : null}
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
