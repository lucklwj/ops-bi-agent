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
  return (
    <section className="border-t border-dashed border-line pt-3" aria-label="分析洞察">
      <p className="text-[15px] font-semibold tracking-tight">{insight.headline}</p>
      {insight.bullets.length ? (
        <ul className="mt-2 list-disc space-y-1 pl-5 text-[13.5px] text-ink-soft">
          {insight.bullets.map((bullet, index) => (
            <li key={index}>{bullet.text}</li>
          ))}
        </ul>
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
        {insight.generated_by === "mock" ? "由离线规则引擎生成" : `由 ${insight.generated_by} 生成`}
      </p>
    </section>
  );
}
