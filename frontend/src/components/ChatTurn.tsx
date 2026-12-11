import { ChartCard } from "./ChartCard";
import { InsightBlock } from "./InsightBlock";
import { StageTimeline } from "./StageTimeline";
import { downloadBrief } from "../lib/exportBrief";
import type { TurnState } from "../lib/types";

interface Props {
  turn: TurnState;
  onAsk: (text: string) => void;
  onOpenSql: (turn: TurnState) => void;
  onPin: (turn: TurnState) => void;
  onFeedback: (turn: TurnState, value: "up" | "down") => void;
}

export function ChatTurn({ turn, onAsk, onOpenSql, onPin, onFeedback }: Props) {
  const showSkeleton = turn.streaming && !turn.chart && !turn.error;

  return (
    <div className="turn">
      <div className="turn-question">{turn.question}</div>
      <div className="answer">
        {turn.stages.length ? <StageTimeline stages={turn.stages} /> : null}
        <div className="answer-body">
          {turn.error ? (
            <div className="notice error">
              <span>✕ {turn.error.message}</span>
              {turn.error.suggestions?.length ? (
                <div className="suggestions">
                  {turn.error.suggestions.map((suggestion) => (
                    <button key={suggestion} onClick={() => onAsk(suggestion)}>
                      {suggestion}
                    </button>
                  ))}
                </div>
              ) : null}
            </div>
          ) : null}

          {turn.notice && !turn.chart ? (
            <div className="notice">
              <span>⚠ {turn.notice.text}</span>
              {turn.notice.suggestions?.length ? (
                <div className="suggestions">
                  {turn.notice.suggestions.map((suggestion) => (
                    <button key={suggestion} onClick={() => onAsk(suggestion)}>
                      {suggestion}
                    </button>
                  ))}
                </div>
              ) : null}
            </div>
          ) : null}

          {turn.chart ? (
            <ChartCard chart={turn.chart.chart} columns={turn.chart.columns} rows={turn.chart.rows} />
          ) : null}

          {showSkeleton ? (
            <div style={{ display: "grid", gap: 10 }}>
              <div className="skeleton" style={{ height: 18, width: "55%" }} />
              <div className="skeleton" style={{ height: 260 }} />
            </div>
          ) : null}

          {turn.insight ? <InsightBlock insight={turn.insight} onAsk={onAsk} /> : null}
        </div>

        {turn.chart ? (
          <div className="answer-actions">
            <button className="btn" onClick={() => onOpenSql(turn)}>
              查看 SQL 与数据明细
            </button>
            <button className="btn" onClick={() => onPin(turn)} disabled={turn.pinned}>
              {turn.pinned ? "已固定到看板" : "固定到看板"}
            </button>
            <button className="btn" onClick={() => downloadBrief(turn)} disabled={!turn.insight}>
              导出简报
            </button>
            <span style={{ flex: 1 }} />
            <button className="btn ghost" onClick={() => onFeedback(turn, "up")} title="准确">
              👍
            </button>
            <button className="btn ghost" onClick={() => onFeedback(turn, "down")} title="不准确">
              👎
            </button>
            {turn.done ? (
              <span style={{ color: "var(--muted-2)", fontSize: 11.5, alignSelf: "center" }}>
                {turn.done.latency_ms} ms · {turn.done.repairs} 次修正
              </span>
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  );
}
