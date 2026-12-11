import { useEffect, useMemo, useRef } from "react";
import { echarts } from "../charts/register";
import { buildChartOption, isKpi, isTable } from "../charts/option";
import { formatValue } from "../lib/format";
import type { ChartSpec } from "../lib/types";

interface Props {
  chart: ChartSpec;
  columns: string[];
  rows: Array<Array<string | number | null>>;
  hideTitle?: boolean;
}

export function ChartCard({ chart, columns, rows, hideTitle }: Props) {
  const ref = useRef<HTMLDivElement | null>(null);
  const option = useMemo(() => buildChartOption(chart, columns, rows), [chart, columns, rows]);

  useEffect(() => {
    if (!ref.current || !option) return;
    const instance = echarts.init(ref.current);
    instance.setOption(option as never, true);
    const observer = new ResizeObserver(() => instance.resize());
    observer.observe(ref.current);
    return () => {
      observer.disconnect();
      instance.dispose();
    };
  }, [option]);

  if (!columns.length || !rows.length) {
    return <div className="empty-state">没有可渲染的数据</div>;
  }

  if (isKpi(chart)) {
    return (
      <div className="chart-wrap">
        <Header chart={chart} hideTitle={hideTitle} />
        <div className="kpi-grid">
          {chart.y.map((metric) => {
            const index = columns.indexOf(metric);
            const value = index >= 0 ? rows[0][index] : null;
            return (
              <div className="kpi" key={metric}>
                <div className="label">{chart.labels[metric] ?? metric}</div>
                <div className="value">{formatValue(value, chart.number_format[metric])}</div>
                {chart.number_format[metric] !== "percent" && chart.unit ? (
                  <div className="hint">单位：{chart.unit}</div>
                ) : null}
              </div>
            );
          })}
        </div>
      </div>
    );
  }

  if (isTable(chart)) {
    return (
      <div className="chart-wrap">
        <Header chart={chart} hideTitle={hideTitle} />
        <TableView chart={chart} columns={columns} rows={rows} />
      </div>
    );
  }

  return (
    <div className="chart-wrap">
      <Header chart={chart} hideTitle={hideTitle} />
      <div className="chart-canvas tall" ref={ref} />
      {chart.type === "pie" && (
        <div className="table-note" style={{ color: "var(--muted-2)", fontSize: 12 }}>
          共 {rows.length} 个分组
        </div>
      )}
    </div>
  );
}

function Header({ chart, hideTitle }: { chart: ChartSpec; hideTitle?: boolean }) {
  const percentOnly = chart.y.length > 0 && chart.y.every((metric) => chart.number_format[metric] === "percent");
  const showUnit = Boolean(chart.unit) && !percentOnly;
  return (
    <div className="chart-title">
      {hideTitle ? null : <h3>{chart.title ?? "分析结果"}</h3>}
      {showUnit ? <span className="unit">单位：{chart.unit}</span> : null}
      {chart.note ? <span className="note">{chart.note}</span> : null}
    </div>
  );
}

export function TableView({
  chart,
  columns,
  rows,
}: {
  chart: ChartSpec;
  columns: string[];
  rows: Array<Array<string | number | null>>;
}) {
  return (
    <div className="table-wrap">
      <table className="data">
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column}>{chart.labels[column] ?? column}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.slice(0, 80).map((row, rowIndex) => (
            <tr key={rowIndex}>
              {row.map((cell, cellIndex) => {
                const column = columns[cellIndex];
                const isNumber = typeof cell === "number";
                return (
                  <td key={cellIndex} className={isNumber ? "num" : ""}>
                    {isNumber ? formatValue(cell, chart.number_format[column]) : (cell ?? "—")}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
