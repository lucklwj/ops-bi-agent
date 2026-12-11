import { useEffect, useRef, useState } from "react";
import { DatasetPicker } from "../components/DatasetPicker";
import { DatasetSummary, ProfilePanel } from "../components/ProfilePanel";
import { QuestionChips } from "../components/QuestionChips";
import { ChatTurn } from "../components/ChatTurn";
import { SqlDrawer } from "../components/SqlDrawer";
import {
  createSession,
  pinTurn,
  sendFeedback,
  streamChat,
  uploadCsv,
} from "../lib/api";
import type {
  ChartPayload,
  Dataset,
  LlmMode,
  QuestionCard,
  SessionPayload,
  TurnState,
} from "../lib/types";

interface Props {
  datasets: Dataset[];
  mode: LlmMode | null;
  onDatasetsChanged: () => void;
}

export function Workbench({ datasets, mode, onDatasetsChanged }: Props) {
  const [session, setSession] = useState<SessionPayload | null>(null);
  const [turns, setTurns] = useState<TurnState[]>([]);
  const [busy, setBusy] = useState(false);
  const [input, setInput] = useState("");
  const [drawer, setDrawer] = useState<ChartPayload | null>(null);
  const [toast, setToast] = useState("");
  const bottomRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns.length, turns[turns.length - 1]?.stages.length]);

  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(""), 2200);
    return () => clearTimeout(timer);
  }, [toast]);

  async function openDataset(dataset: Dataset) {
    setBusy(true);
    try {
      const payload = await createSession(dataset.id);
      setSession(payload);
      setTurns([]);
    } catch (error) {
      setToast(`打开数据集失败：${(error as Error).message}`);
    } finally {
      setBusy(false);
    }
  }

  async function handleUpload(file: File) {
    setBusy(true);
    try {
      const result = await uploadCsv(file);
      onDatasetsChanged();
      const payload = await createSession(result.upload_id);
      setSession(payload);
      setTurns([]);
      setToast(`已解析 ${result.dataset.rows.toLocaleString("zh-CN")} 行，字段概览已就绪`);
    } catch (error) {
      setToast(`上传失败：${(error as Error).message}`);
    } finally {
      setBusy(false);
    }
  }

  function updateTurn(id: string, patch: Partial<TurnState> | ((turn: TurnState) => Partial<TurnState>)) {
    setTurns((current) =>
      current.map((turn) => (turn.id === id ? { ...turn, ...(typeof patch === "function" ? patch(turn) : patch) } : turn)),
    );
  }

  async function ask(text: string, spec?: Record<string, unknown>) {
    if (!session || busy || !text.trim()) return;
    const id = `local-${Date.now()}`;
    const question = text.trim();
    setInput("");
    setTurns((current) => [
      ...current,
      { id, question, stages: [], streaming: true },
    ]);
    setBusy(true);
    try {
      await streamChat(session.session_id, question, spec ?? null, {
        onStage: (stage) =>
          updateTurn(id, (turn) => ({ stages: [...turn.stages, stage] })),
        onChart: (chart) => updateTurn(id, { chart }),
        onInsight: (insight) => updateTurn(id, { insight }),
        onNotice: (notice) => updateTurn(id, { notice }),
        onError: (error) => updateTurn(id, { error }),
        onDone: (done) => updateTurn(id, { done, streaming: false }),
      });
    } catch (error) {
      updateTurn(id, { error: { code: "NETWORK", message: (error as Error).message }, streaming: false });
    } finally {
      setBusy(false);
      updateTurn(id, { streaming: false });
    }
  }

  async function pin(turn: TurnState) {
    if (!turn.chart) return;
    try {
      await pinTurn(turn.chart.turn_id, turn.question);
      updateTurn(turn.id, { pinned: true });
      setToast("已固定到分析看板");
    } catch (error) {
      setToast(`固定失败：${(error as Error).message}`);
    }
  }

  async function feedback(turn: TurnState, value: "up" | "down") {
    if (!turn.chart) return;
    try {
      await sendFeedback(turn.chart.turn_id, value);
      setToast(value === "up" ? "已记录：结论准确" : "已记录：将用于口径复盘");
    } catch {
      setToast("反馈未保存");
    }
  }

  if (!session) {
    return (
      <>
        <DatasetPicker
          datasets={datasets}
          mode={mode}
          busy={busy}
          onSelect={openDataset}
          onUpload={handleUpload}
        />
        {toast ? <div className="toast">{toast}</div> : null}
      </>
    );
  }

  const dataset = session.dataset;

  return (
    <div className="workbench">
      <aside className="rail">
        <div className="panel">
          <div className="panel-head">
            <h2>当前数据集</h2>
            <button
              className="btn ghost"
              style={{ marginLeft: "auto", padding: "2px 8px", fontSize: 11.5 }}
              onClick={() => {
                setSession(null);
                setTurns([]);
              }}
            >
              切换
            </button>
          </div>
          <div className="panel-body">
            <DatasetSummary dataset={dataset} />
          </div>
        </div>

        <div className="panel">
          <div className="panel-head">
            <h2>试试这样问</h2>
          </div>
          <div className="panel-body">
            <QuestionChips
              questions={dataset.questions}
              disabled={busy}
              onAsk={(question: QuestionCard) => ask(question.text, question.spec)}
            />
          </div>
        </div>

        <ProfilePanel dataset={dataset} />
      </aside>

      <section className="chat">
        {turns.length === 0 ? (
          <div className="panel">
            <div className="empty-state">
              <div>
                <div className="empty-icon">BI</div>
                <div style={{ fontWeight: 600, color: "var(--ink)" }}>数据已就绪：{dataset.rows.toLocaleString("zh-CN")} 行</div>
                <div style={{ marginTop: 4 }}>
                  点左侧推荐问题冷启动，或直接用日常话提问，例如「{dataset.questions[0]?.text ?? "各维度对比"}」。
                </div>
              </div>
            </div>
          </div>
        ) : null}

        {turns.map((turn) => (
          <ChatTurn
            key={turn.id}
            turn={turn}
            onAsk={ask}
            onOpenSql={(item) => item.chart && setDrawer(item.chart)}
            onPin={pin}
            onFeedback={feedback}
          />
        ))}

        <div ref={bottomRef} />

        <div className="composer">
          <textarea
            value={input}
            placeholder={busy ? "正在分析…" : "用日常话提问，例如：近三个月各渠道转化率对比"}
            rows={1}
            onChange={(event) => setInput(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                ask(input);
              }
            }}
            disabled={busy}
          />
          <button className="btn primary" onClick={() => ask(input)} disabled={busy || !input.trim()}>
            {busy ? "分析中" : "发送"}
          </button>
        </div>
        <div className="hint" style={{ color: "var(--muted-2)", fontSize: 11.5, paddingLeft: 4 }}>
          Enter 发送 · Shift+Enter 换行 · 数据截至 {dataset.anchor ?? "—"}（相对时间以此为锚点）
        </div>
      </section>

      {drawer ? <SqlDrawer chart={drawer} onClose={() => setDrawer(null)} /> : null}
      {toast ? <div className="toast">{toast}</div> : null}
    </div>
  );
}
