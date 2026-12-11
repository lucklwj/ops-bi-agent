import { useCallback, useEffect, useState } from "react";
import { Workbench } from "./pages/Workbench";
import { Board } from "./pages/Board";
import { Monitor } from "./pages/Monitor";
import { fetchDatasets } from "./lib/api";
import type { Dataset, LlmMode } from "./lib/types";

type Tab = "workbench" | "board" | "monitor";

const TABS: Array<{ key: Tab; label: string }> = [
  { key: "workbench", label: "分析工作台" },
  { key: "board", label: "我的看板" },
  { key: "monitor", label: "监控" },
];

export default function App() {
  const [tab, setTab] = useState<Tab>("workbench");
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [mode, setMode] = useState<LlmMode | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const payload = await fetchDatasets();
      setDatasets(payload.datasets);
      setMode(payload.mode);
      setError("");
    } catch (err) {
      setError((err as Error).message);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="logo">BI</span>
          <div>
            运营对话式自助 BI
            <small>数据接入 · 提问洞察 · 结果复用</small>
          </div>
        </div>
        <nav className="tabs">
          {TABS.map((item) => (
            <button
              key={item.key}
              className={tab === item.key ? "active" : ""}
              onClick={() => setTab(item.key)}
            >
              {item.label}
            </button>
          ))}
        </nav>
        <div className="topbar-right">
          {mode ? (
            <span className={`mode-badge ${mode.mode}`}>
              <span className="dot" />
              {mode.mode === "mock" ? "离线规则模式" : `DeepSeek · ${mode.model}`}
            </span>
          ) : null}
        </div>
      </header>

      <main className="page">
        {error ? (
          <div className="notice error" style={{ marginBottom: 16 }}>
            无法连接后端：{error}
          </div>
        ) : null}
        {tab === "workbench" ? (
          <Workbench datasets={datasets} mode={mode} onDatasetsChanged={load} />
        ) : null}
        {tab === "board" ? <Board /> : null}
        {tab === "monitor" ? <Monitor /> : null}
      </main>
    </div>
  );
}
