import { useRef, useState } from "react";
import type { Dataset, LlmMode } from "../lib/types";

interface Props {
  datasets: Dataset[];
  mode: LlmMode | null;
  busy: boolean;
  onSelect: (dataset: Dataset) => void;
  onUpload: (file: File) => void;
}

const CAPABILITY_LABELS: Record<string, string> = {
  time_series: "时间序列",
  transaction_grain: "交易明细",
  customer_level: "客户级",
  returns: "含退货",
  category: "品类",
  rfm: "RFM 分层",
};

export function DatasetPicker({ datasets, mode, busy, onSelect, onUpload }: Props) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [dragging, setDragging] = useState(false);

  function handleFiles(files: FileList | null) {
    const file = files?.[0];
    if (file) onUpload(file);
  }

  return (
    <div>
      <div className="hero">
        <h1>对话式自助 BI</h1>
        <p>
          不需要任何数据库配置：点一个内置数据集，或拖入你自己导出的 CSV，然后直接用日常话提问。
          每一步口径、SQL 与明细都可以展开核对。
        </p>
      </div>

      <div className="dataset-grid">
        {datasets.map((dataset) => (
          <button
            key={dataset.id}
            className={`dataset-card${dataset.ready ? "" : " disabled"}`}
            disabled={!dataset.ready || busy}
            onClick={() => dataset.ready && onSelect(dataset)}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <h3>{dataset.name}</h3>
              {dataset.ready ? (
                <span className="chip good">就绪</span>
              ) : (
                <span className="chip warn">未就绪</span>
              )}
            </div>
            <div className="meta">
              <span>{dataset.subtitle}</span>
              {dataset.rows ? <span>{dataset.rows.toLocaleString("zh-CN")} 行</span> : null}
              {dataset.anchor ? <span>数据截至 {dataset.anchor}</span> : null}
            </div>
            <div className="meta">
              {Object.entries(dataset.capabilities)
                .filter(([key, value]) => value && key !== "upload")
                .slice(0, 5)
                .map(([key, value]) => (
                  <span className="chip" key={key}>
                    {CAPABILITY_LABELS[key] ?? key}
                    {value === "cohort" ? "（注册）" : ""}
                  </span>
                ))}
            </div>
            {dataset.ready ? (
              <div style={{ color: "var(--muted)", fontSize: 12.5 }}>
                推荐问题：{dataset.questions.slice(0, 2).map((question) => question.text).join(" · ")}
              </div>
            ) : (
              <div style={{ color: "var(--amber)", fontSize: 12.5 }}>{dataset.missing_reason}</div>
            )}
          </button>
        ))}

        <label
          className={`upload-zone${dragging ? " drag" : ""}`}
          onDragOver={(event) => {
            event.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(event) => {
            event.preventDefault();
            setDragging(false);
            handleFiles(event.dataTransfer.files);
          }}
        >
          <input
            ref={inputRef}
            type="file"
            accept=".csv,.tsv,.txt,.xlsx"
            onChange={(event) => handleFiles(event.target.files)}
            disabled={busy}
          />
          <strong>{busy ? "正在解析…" : "拖入 CSV / 点击上传"}</strong>
          <span>支持 UTF-8 / GBK，≤ 50MB 或 200 万行</span>
          <span style={{ fontSize: 11.5 }}>上传后自动生成字段概览与推荐问题</span>
        </label>
      </div>

      {mode ? (
        <div className={`mode-banner ${mode.mode}`} style={{ marginTop: 18 }}>
          <span className={`mode-badge ${mode.mode}`}>
            <span className="dot" />
            {mode.mode === "mock" ? "离线规则模式" : `DeepSeek · ${mode.model}`}
          </span>
          <span style={{ color: "var(--muted)", fontSize: 12.5 }}>{mode.message}</span>
        </div>
      ) : null}
    </div>
  );
}
