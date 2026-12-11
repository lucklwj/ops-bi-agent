import { useState } from "react";
import { TableView } from "./ChartCard";
import { formatValue } from "../lib/format";
import type { ChartPayload } from "../lib/types";

interface Props {
  chart: ChartPayload;
  onClose: () => void;
}

interface SpecShape {
  metrics?: string[];
  dimensions?: string[];
  filters?: Array<{ field: string; op: string; value: unknown }>;
  time?: { range?: { start?: string; end?: string }; relative?: string; grain?: string };
}

export function SqlDrawer({ chart, onClose }: Props) {
  const [copied, setCopied] = useState(false);
  const spec = (chart.spec ?? {}) as SpecShape;

  async function copy() {
    try {
      await navigator.clipboard.writeText(chart.sql);
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  }

  return (
    <div className="drawer-mask" onClick={onClose}>
      <div className="drawer" onClick={(event) => event.stopPropagation()}>
        <div className="drawer-head">
          <h3>查看 SQL 与数据明细</h3>
          <span style={{ color: "var(--muted)", fontSize: 12 }}>
            {chart.row_count} 行{chart.truncated ? "（已截断）" : ""}
          </span>
          <div className="spacer" />
          <button className="btn" onClick={copy}>
            {copied ? "已复制" : "复制 SQL"}
          </button>
          <button className="btn ghost" onClick={onClose}>
            关闭
          </button>
        </div>
        <div className="drawer-body">
          <div>
            <div style={{ color: "var(--muted)", fontSize: 12, marginBottom: 6 }}>本次口径</div>
            <div className="spec-chips">
              {(spec.metrics ?? []).map((metric) => (
                <span className="chip" key={metric}>
                  指标 · {chart.chart.labels[metric] ?? metric}
                </span>
              ))}
              {(spec.dimensions ?? []).map((dimension) => (
                <span className="chip" key={dimension}>
                  维度 · {chart.chart.labels[dimension] ?? dimension}
                </span>
              ))}
              {spec.time?.range?.start ? (
                <span className="chip">
                  区间 · {spec.time.range.start} ~ {spec.time.range.end}
                </span>
              ) : null}
              {(spec.filters ?? []).map((filter, index) => (
                <span className="chip" key={index}>
                  过滤 · {filter.field} {filter.op} {filter.value === null ? "" : String(filter.value)}
                </span>
              ))}
            </div>
          </div>

          <div>
            <div style={{ color: "var(--muted)", fontSize: 12, marginBottom: 6 }}>
              只读 SQL（与实际执行完全一致）
            </div>
            <pre className="sql">{chart.sql}</pre>
          </div>

          <div>
            <div style={{ color: "var(--muted)", fontSize: 12, marginBottom: 6 }}>数据明细</div>
            <TableView chart={chart.chart} columns={chart.columns} rows={chart.rows} />
          </div>

          <div style={{ color: "var(--muted-2)", fontSize: 11.5 }}>
            图表、SQL 与明细来自同一次查询（同一 sql_id），因此口径可以逐行核对。
          </div>
        </div>
      </div>
    </div>
  );
}

export function describeMetricValue(value: unknown, format?: string): string {
  return formatValue(value, format);
}
