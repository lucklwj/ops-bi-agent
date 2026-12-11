import type { Insight } from "../lib/types";

export function InsightBlock({
  insight,
  onAsk,
}: {
  insight: Insight;
  onAsk: (text: string) => void;
}) {
  return (
    <div className="insight">
      <div className="headline">{insight.headline}</div>
      {insight.bullets.length ? (
        <ul className="bullets">
          {insight.bullets.map((bullet, index) => (
            <li key={index}>{bullet.text}</li>
          ))}
        </ul>
      ) : null}
      {insight.caveats.length ? (
        <div className="caveats">
          {insight.caveats.map((caveat, index) => (
            <div className="caveat" key={index}>
              <span>⚠</span>
              <span>{caveat}</span>
            </div>
          ))}
        </div>
      ) : null}
      {insight.next_suggestions.length ? (
        <div className="next">
          {insight.next_suggestions.map((suggestion) => (
            <button key={suggestion} onClick={() => onAsk(suggestion)}>
              继续：{suggestion}
            </button>
          ))}
        </div>
      ) : null}
      <div style={{ marginTop: 6, color: "var(--muted-2)", fontSize: 11 }}>
        {insight.generated_by === "mock" ? "由离线规则引擎生成" : `由 ${insight.generated_by} 生成`}
      </div>
    </div>
  );
}
