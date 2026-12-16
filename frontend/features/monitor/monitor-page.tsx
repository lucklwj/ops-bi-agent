"use client";

import { useCallback, useEffect, useState } from "react";
import { Activity } from "lucide-react";
import { Card, PanelHeading } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { DailyChart } from "@/features/monitor/daily-chart";
import { getMonitor } from "@/lib/api/client";
import { normalizeError } from "@/lib/api/errors";
import type { MonitorSummary } from "@/lib/api/types";
import { compactTokens, relativeTime } from "@/lib/format";

const STAGE_LABEL: Record<string, string> = {
  plan: "拆解口径",
  compile: "生成查询",
  exec: "执行",
  verify: "校验",
  present: "洞察",
};

type State = "loading" | "ready" | "failed";

export default function MonitorPage() {
  const [state, setState] = useState<State>("loading");
  const [days, setDays] = useState(7);
  const [summary, setSummary] = useState<MonitorSummary | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async (range: number) => {
    setState("loading");
    setError("");
    try {
      const payload = await getMonitor(range);
      setSummary(payload);
      setState("ready");
    } catch (loadError) {
      setError(normalizeError(loadError).userMessage);
      setState("failed");
    }
  }, []);

  useEffect(() => {
    void load(days);
  }, [days, load]);

  if (state === "loading" && !summary) {
    return (
      <div className="space-y-4" aria-busy="true" aria-live="polite">
        <span className="sr-only">正在加载监控数据</span>
        <Skeleton className="h-6 w-40" />
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {[0, 1, 2, 3].map((index) => (
            <Skeleton key={index} className="h-24" />
          ))}
        </div>
        <Skeleton className="h-64" />
      </div>
    );
  }

  if (state === "failed" || !summary) {
    return <ErrorState title="监控数据加载失败" message={error} onRetry={() => void load(days)} />;
  }

  const stages = Object.entries(summary.stage_latency).sort((a, b) => b[1].p95 - a[1].p95);
  const maxStage = Math.max(1, ...stages.map(([, value]) => value.p95));
  const totalTokens = summary.tokens.in + summary.tokens.out;

  return (
    <div className="space-y-4">
      <header className="flex flex-wrap items-baseline gap-2.5">
        <h1 className="text-[22px] font-semibold tracking-[-0.03em]">运行监控</h1>
        <p className="text-[12.5px] text-muted">耗时 · Token · 自愈率</p>
        <div className="ml-auto">
          <label htmlFor="range" className="sr-only">
            统计时间范围
          </label>
          <select
            id="range"
            value={days}
            onChange={(event) => setDays(Number(event.target.value))}
            className="min-h-11 rounded-[10px] border border-line bg-surface px-2.5 text-[13px] md:min-h-9"
          >
            <option value={1}>近 1 天</option>
            <option value={7}>近 7 天</option>
            <option value={30}>近 30 天</option>
          </select>
        </div>
      </header>

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Card className="px-4 py-3">
          <p className="text-[12px] text-muted">单轮时延 p50 / p95</p>
          <p className="text-2xl font-bold tracking-tight">
            {summary.latency.p50}
            <span className="ml-1 text-[14px] font-normal text-muted">ms</span>
          </p>
          <p className="text-[11.5px] text-faint">
            p95 {summary.latency.p95} ms · max {summary.latency.max} ms
          </p>
        </Card>
        <Card className="px-4 py-3">
          <p className="text-[12px] text-muted">Token 消耗（{days} 天）</p>
          <p className="text-2xl font-bold tracking-tight">{compactTokens(totalTokens)}</p>
          <p className="text-[11.5px] text-faint">
            入 {compactTokens(summary.tokens.in)} / 出 {compactTokens(summary.tokens.out)}
          </p>
        </Card>
        <Card className="px-4 py-3">
          <p className="text-[12px] text-muted">SQL 首次通过率</p>
          <p className="text-2xl font-bold tracking-tight">{Math.round(summary.first_pass_rate * 100)}%</p>
          <p className="text-[11.5px] text-faint">
            共 {summary.total_turns} 轮 · 成功率 {Math.round(summary.ok_rate * 100)}%
          </p>
        </Card>
        <Card className="px-4 py-3">
          <p className="text-[12px] text-muted">自愈率</p>
          <p className="text-2xl font-bold tracking-tight">{Math.round(summary.self_heal_rate * 100)}%</p>
          <p className="text-[11.5px] text-faint">首次失败后自动修正成功</p>
        </Card>
      </div>

      <div className="grid gap-4 lg:grid-cols-[1.4fr_1fr]">
        <Card>
          <PanelHeading>阶段耗时（p95）</PanelHeading>
          <div className="px-4 pb-4">
            {stages.length === 0 ? (
              <p className="py-6 text-center text-sm text-muted">还没有运行数据</p>
            ) : (
              <ul className="space-y-2">
                {stages.map(([stage, value]) => (
                  <li key={stage} className="flex items-center gap-2 text-[12.5px]">
                    <span className="w-[72px] text-ink-soft">{STAGE_LABEL[stage] ?? stage}</span>
                    <span className="h-1.5 w-[120px] overflow-hidden rounded-full bg-line">
                      <span
                        className="block h-full rounded-full bg-primary"
                        style={{ width: `${(value.p95 / maxStage) * 100}%` }}
                      />
                    </span>
                    <span className="w-[76px] text-right">p95 {value.p95} ms</span>
                    <span className="w-[56px] text-right text-faint">{value.count} 次</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </Card>

        <Card>
          <PanelHeading>错误分布</PanelHeading>
          <div className="px-4 pb-4">
            {Object.keys(summary.errors).length === 0 ? (
              <p className="py-6 text-center text-sm text-muted">没有错误，很好</p>
            ) : (
              <ul className="space-y-1.5">
                {Object.entries(summary.errors).map(([code, count]) => (
                  <li key={code} className="flex items-center gap-2 border-b border-dashed border-line/70 py-1 text-[12.5px] last:border-0">
                    <code className="flex-1 truncate font-mono text-[11.5px]">{code}</code>
                    <span>{count}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </Card>
      </div>

      <Card>
        <PanelHeading>每日 Token</PanelHeading>
        <div className="px-4 pb-4">
          <DailyChart daily={summary.daily} />
        </div>
      </Card>

      <Card>
        <PanelHeading>最近失败轮次</PanelHeading>
        <div className="px-4 pb-4">
          {summary.recent_failures.length === 0 ? (
            <EmptyState
              icon={<Activity aria-hidden className="h-5 w-5" />}
              title={`近 ${days} 天没有失败轮次`}
              description="失败的轮次会连同错误码一起记录在这里。"
            />
          ) : (
            <ul className="space-y-1.5">
              {summary.recent_failures.map((failure) => (
                <li
                  key={failure.turn_id}
                  className="flex items-center gap-2 border-b border-dashed border-line/70 py-1 text-[12.5px] last:border-0"
                >
                  <span className="rounded-full border border-warning-border bg-warning-soft px-2 py-0.5 text-[11px] text-warning">
                    {failure.status}
                  </span>
                  <span className="flex-1 truncate">{failure.question}</span>
                  <span className="text-[11.5px] text-faint">{relativeTime(failure.created_at)}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </Card>
    </div>
  );
}
