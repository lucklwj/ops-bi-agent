import { useEffect, useRef, useState } from "react";
import { echarts } from "../charts/register";
import { fetchMonitor } from "../lib/api";
import { compactTokens, relativeTime } from "../lib/format";
import type { MonitorSummary } from "../lib/types";

const STAGE_LABEL: Record<string, string> = {
  plan: "拆解口径",
  compile: "生成查询",
  exec: "执行",
  verify: "校验",
  present: "洞察",
};

export function Monitor() {
  const [summary, setSummary] = useState<MonitorSummary | null>(null);
  const [days, setDays] = useState(7);
  const [error, setError] = useState("");
  const ref = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    fetchMonitor(days)
      .then(setSummary)
      .catch((err: Error) => setError(err.message));
  }, [days]);

  useEffect(() => {
    if (!summary || !ref.current) return;
    const instance = echarts.init(ref.current);
    const daysList = Object.keys(summary.daily);
    instance.setOption({
      grid: { left: 8, right: 16, top: 20, bottom: 8, containLabel: true },
      tooltip: { trigger: "axis" },
      legend: { bottom: 0, icon: "roundRect", itemWidth: 10, itemHeight: 10 },
      xAxis: { type: "category", data: daysList, axisTick: { show: false }, axisLine: { lineStyle: { color: "#e2e8f0" } } },
      yAxis: { type: "value", splitLine: { lineStyle: { color: "#f1f5f9" } } },
      series: [
        {
          name: "Token 输入",
          type: "bar",
          stack: "tokens",
          data: daysList.map((day) => summary.daily[day].tokens_in),
          itemStyle: { color: "#2f6fed", borderRadius: [3, 3, 0, 0] },
        },
        {
          name: "Token 输出",
          type: "bar",
          stack: "tokens",
          data: daysList.map((day) => summary.daily[day].tokens_out),
          itemStyle: { color: "#14b8a6" },
        },
      ],
    } as never);
    const observer = new ResizeObserver(() => instance.resize());
    observer.observe(ref.current);
    return () => {
      observer.disconnect();
      instance.dispose();
    };
  }, [summary]);

  if (error) return <div className="empty-state">监控数据加载失败：{error}</div>;
  if (!summary) return <div className="empty-state">加载监控…</div>;

  const stages = Object.entries(summary.stage_latency).sort(
    (a, b) => b[1].p95 - a[1].p95,
  );
  const maxStage = Math.max(1, ...stages.map(([, value]) => value.p95));

  return (
    <div>
      <div style={{ display: "flex", alignItems: "baseline", gap: 10, marginBottom: 16 }}>
        <h2 style={{ margin: 0, fontSize: 20 }}>运行监控</h2>
        <span style={{ color: "var(--muted)", fontSize: 12.5 }}>耗时 · Token · 自愈率</span>
        <span style={{ flex: 1 }} />
        <select
          value={days}
          onChange={(event) => setDays(Number(event.target.value))}
          style={{ border: "1px solid var(--line)", borderRadius: 8, padding: "5px 8px", background: "#fff" }}
        >
          <option value={1}>近 1 天</option>
          <option value={7}>近 7 天</option>
          <option value={30}>近 30 天</option>
        </select>
      </div>

      <div className="monitor-grid">
        <div className="metric-card">
          <div className="label">单轮时延 p50 / p95</div>
          <div className="value">
            {summary.latency.p50} <span style={{ fontSize: 14, color: "var(--muted)" }}>ms</span>
          </div>
          <div className="sub">p95 {summary.latency.p95} ms · max {summary.latency.max} ms</div>
        </div>
        <div className="metric-card">
          <div className="label">Token 消耗（{days} 天）</div>
          <div className="value">{compactTokens(summary.tokens.in + summary.tokens.out)}</div>
          <div className="sub">
            入 {compactTokens(summary.tokens.in)} / 出 {compactTokens(summary.tokens.out)}
          </div>
        </div>
        <div className="metric-card">
          <div className="label">SQL 首次通过率</div>
          <div className="value">{Math.round(summary.first_pass_rate * 100)}%</div>
          <div className="sub">共 {summary.total_turns} 轮 · 成功率 {Math.round(summary.ok_rate * 100)}%</div>
        </div>
        <div className="metric-card">
          <div className="label">自愈率</div>
          <div className="value">{Math.round(summary.self_heal_rate * 100)}%</div>
          <div className="sub">首次失败后自动修正成功</div>
        </div>
      </div>

      <div className="monitor-row">
        <div className="panel">
          <div className="panel-head">
            <h2>阶段耗时（p95）</h2>
          </div>
          <div className="panel-body">
            <div className="list">
              {stages.length ? (
                stages.map(([stage, value]) => (
                  <div className="list-row" key={stage}>
                    <span style={{ width: 72 }}>{STAGE_LABEL[stage] ?? stage}</span>
                    <div className="bar-track">
                      <div className="bar-fill" style={{ width: `${(value.p95 / maxStage) * 100}%` }} />
                    </div>
                    <span style={{ width: 76, textAlign: "right" }}>p95 {value.p95} ms</span>
                    <span style={{ width: 56, textAlign: "right", color: "var(--muted-2)" }}>{value.count} 次</span>
                  </div>
                ))
              ) : (
                <div className="empty-state">还没有运行数据</div>
              )}
            </div>
          </div>
        </div>

        <div className="panel">
          <div className="panel-head">
            <h2>错误分布</h2>
          </div>
          <div className="panel-body">
            <div className="list">
              {Object.keys(summary.errors).length ? (
                Object.entries(summary.errors).map(([code, count]) => (
                  <div className="list-row" key={code}>
                    <span className="grow" style={{ fontFamily: "var(--mono)", fontSize: 11.5 }}>
                      {code}
                    </span>
                    <span>{count}</span>
                  </div>
                ))
              ) : (
                <div className="empty-state">没有错误，很好</div>
              )}
            </div>
          </div>
        </div>
      </div>

      <div className="panel" style={{ marginTop: 16 }}>
        <div className="panel-head">
          <h2>每日 Token</h2>
        </div>
        <div className="panel-body">
          {summary.tokens.in + summary.tokens.out === 0 ? (
            <div className="empty-state" style={{ padding: "28px 12px" }}>
              离线规则模式不消耗 Token；在 .env 配置 DEEPSEEK_API_KEY 后，这里会显示真实计量
            </div>
          ) : (
            <div ref={ref} style={{ height: 240 }} />
          )}
        </div>
      </div>

      <div className="panel" style={{ marginTop: 16 }}>
        <div className="panel-head">
          <h2>最近失败轮次</h2>
        </div>
        <div className="panel-body">
          <div className="list">
            {summary.recent_failures.length ? (
              summary.recent_failures.map((failure) => (
                <div className="list-row" key={failure.turn_id}>
                  <span className="chip warn">{failure.status}</span>
                  <span className="grow">{failure.question}</span>
                  <span style={{ color: "var(--muted-2)", fontSize: 11.5 }}>{relativeTime(failure.created_at)}</span>
                </div>
              ))
            ) : (
              <div className="empty-state">近 {days} 天没有失败轮次</div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
