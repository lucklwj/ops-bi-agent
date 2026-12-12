"use client";

import { AlertTriangle } from "lucide-react";
import type { Insight } from "@/lib/api/types";

export function InsightBlock({
  insight,
  onAsk,
}: {
  insight: Insight;
  onAsk: (text: string) => void;
}) {
  const facts = insight.facts?.length
    ? insight.facts
    : (insight.bullets ?? []).map((bullet) => ({ text: bullet.text }));
  const hypotheses = insight.hypotheses ?? [];

  return (
    <section className="border-t border-dashed border-line pt-3" aria-label="分析洞察">
      <p className="text-[15px] font-semibold tracking-tight">{insight.headline}</p>

      {facts.length ? (
        <div className="mt-2">
          <h4 className="text-[11px] font-semibold tracking-[0.08em] text-muted uppercase">数据事实</h4>
          <ul className="mt-1 list-disc space-y-1 pl-5 text-[13.5px] text-ink-soft">
            {facts.map((fact, index) => (
              <li key={index}>{fact.text}</li>
            ))}
          </ul>
        </div>
      ) : null}

      {hypotheses.length ? (
        <div className="mt-2.5 rounded-lg border border-dashed border-[#c7d2fe] bg-[#f5f7ff] px-3 py-2">
          <h4 className="flex items-center gap-1.5 text-[11px] font-semibold tracking-[0.08em] text-[#4338ca] uppercase">
            归因推测
            <span className="rounded-full border border-[#c7d2fe] bg-white px-1.5 py-0 text-[10px] font-medium tracking-normal text-[#4338ca] normal-case">
              待验证
            </span>
          </h4>
          <ul className="mt-1 list-disc space-y-1 pl-5 text-[13px] text-ink-soft">
            {hypotheses.map((hypothesis, index) => (
              <li key={index}>
                {hypothesis.text}
                {hypothesis.basis ? (
                  <span className="ml-1 text-[11.5px] text-faint">（依据：{hypothesis.basis}）</span>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {insight.caveats.length ? (
        <div className="mt-2 space-y-1">
          {insight.caveats.map((caveat, index) => (
            <p
              key={index}
              className="flex gap-1.5 rounded-lg border border-[#fde68a] bg-warning-soft px-2.5 py-1.5 text-[12px] text-warning"
            >
              <AlertTriangle aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>{caveat}</span>
            </p>
          ))}
        </div>
      ) : null}
      {insight.next_suggestions.length ? (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {insight.next_suggestions.map((suggestion) => (
            <button
              key={suggestion}
              type="button"
              onClick={() => onAsk(suggestion)}
              className="rounded-full border border-dashed border-[#bfd3fb] bg-primary-soft px-2.5 py-0.5 text-[12px] text-primary hover:border-solid"
            >
              继续：{suggestion}
            </button>
          ))}
        </div>
      ) : null}
      <p className="mt-1.5 text-[11px] text-faint">
        {insight.generated_by === "mock"
          ? "由离线规则引擎生成"
          : insight.generated_by === "local"
            ? "本地生成（严格数据出境模式）"
            : `由 ${insight.generated_by} 生成`}
      </p>
    </section>
  );
}
