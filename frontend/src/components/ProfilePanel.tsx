import type { Dataset } from "../lib/types";

export function DatasetSummary({ dataset }: { dataset: Dataset }) {
  return (
    <div className="dataset-summary">
      <h3>{dataset.name}</h3>
      <p>{dataset.subtitle}</p>
      <dl className="kv">
        <dt>行 × 列</dt>
        <dd>
          {dataset.rows.toLocaleString("zh-CN")} × {dataset.columns.length}
        </dd>
        <dt>数据截至</dt>
        <dd>{dataset.anchor ?? "—"}</dd>
        <dt>粒度</dt>
        <dd>{dataset.grain || "—"}</dd>
        <dt>来源</dt>
        <dd style={{ fontSize: 11.5 }}>{dataset.source || "—"}</dd>
      </dl>
      {dataset.traps.length ? (
        <div className="traps">
          <strong>口径提醒</strong>
          <ul>
            {dataset.traps.slice(0, 4).map((trap) => (
              <li key={trap}>{trap}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

export function ProfilePanel({ dataset }: { dataset: Dataset }) {
  return (
    <div className="panel">
      <div className="panel-head">
        <h2>字段概览</h2>
        <span className="chip" style={{ marginLeft: "auto" }}>
          {dataset.columns.length} 列
        </span>
      </div>
      <div className="panel-body">
        <div className="fields">
          {dataset.columns.map((column) => (
            <div className="field-row" key={column.name}>
              <span className="name">{column.name}</span>
              <span className="label">{column.label}</span>
              {column.is_constant ? (
                <span className="null">常量</span>
              ) : column.null_ratio > 0 ? (
                <span className="null">缺失 {(column.null_ratio * 100).toFixed(1)}%</span>
              ) : null}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
