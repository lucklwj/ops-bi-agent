"use client";

import { AlertTriangle } from "lucide-react";
import type { Insight } from "@/lib/api/types";

function stepLabel(stepId: string): string {
  const match = /^s(\d+)$/.exec(stepId);
  return match ? `步骤 ${match[1]}` : stepId;
}

function StepBadge({
  stepId,
  onOpenStep,
}: {
  stepId?: string;
  onOpenStep?: (stepId: string) => void;
}) {
  if (!stepId) return null;
  if (onOpenStep) {
    return (
      <button
        type="button"
        onClick={() => onOpenStep(stepId)}
        title={`查看${stepLabel(stepId)}的 SQL 与明细`}
        className="ml-1.5 rounded-full border border-primary-border bg-primary-soft px-1.5 py-0 text-[10.5px] font-medium text-primary align-middle"
      >
        {stepLabel(stepId)}
      </button>
    );
  }
  return (
    <span className="ml-1.5 rounded-full border border-line bg-surface-muted px-1.5 py-0 text-[10.5px] text-faint align-middle">
      {stepLabel(stepId)}
    </span>
  );
}

export function InsightBlock({
  insight,
  onAsk,
  onOpenStep,
  compact = false,
}: {
  insight: Insight;
  onAsk?: (text: string) => void;
  onOpenStep?: (stepId: string) => void;
  compact?: boolean;
}) {
  const facts = insight.facts?.length
    ? insight.facts
    : (insight.bullets ?? []).map((bullet) => ({ text: bullet.text }));
  const hypotheses = insight.hypotheses ?? [];
  const factsShown = compact ? facts.slice(0, 3) : facts;
  const hypothesesShown = compact ? hypotheses.slice(0, 2) : hypotheses;
  const caveatsShown = compact ? insight.caveats.slice(0, 2) : insight.caveats;
  const hiddenCount =
    facts.length - factsShown.length +
    hypotheses.length - hypothesesShown.length +
    insight.caveats.length - caveatsShown.length;

  return (
    <section className="border-t border-dashed border-line pt-3" aria-label="分析洞察">
      <p className="text-[15px] font-semibold tracking-tight">{insight.headline}</p>

      {factsShown.length ? (
        <div className="mt-2">
          <h4 className="text-[11px] font-semibold tracking-[0.08em] text-muted uppercase">数据事实</h4>
          <ul className="mt-1 list-disc space-y-1 pl-5 text-[13.5px] text-ink-soft">
            {factsShown.map((fact, index) => {
              const stepId =
                "step_id" in fact && typeof fact.step_id === "string" ? fact.step_id : undefined;
              return (
                <li key={index}>
                  <span>{fact.text}</span>
                  <StepBadge stepId={stepId} onOpenStep={onOpenStep} />
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}

      {hypothesesShown.length ? (
        <div className="mt-2.5 rounded-lg border border-dashed border-line-strong bg-surface-muted px-3 py-2">
          <h4 className="flex items-center gap-1.5 text-[11px] font-semibold tracking-[0.08em] text-muted uppercase">
            归因推测
            <span className="rounded-full border border-line bg-white px-1.5 py-0 text-[10px] font-medium tracking-normal text-muted normal-case">
              待验证
            </span>
          </h4>
          <ul className="mt-1 list-disc space-y-1 pl-5 text-[13px] text-ink-soft">
            {hypothesesShown.map((hypothesis, index) => (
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

      {caveatsShown.length ? (
        <div className="mt-2 space-y-1">
          {caveatsShown.map((caveat, index) => (
            <p
              key={index}
              className="flex gap-1.5 rounded-lg border border-warning-border bg-warning-soft px-2.5 py-1.5 text-[12px] text-warning"
            >
              <AlertTriangle aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>{caveat}</span>
            </p>
          ))}
        </div>
      ) : null}

      {compact && hiddenCount > 0 ? (
        <details className="mt-2 rounded-lg border border-line bg-surface-muted px-2.5 py-1.5">
          <summary className="cursor-pointer text-[11.5px] text-muted">
            展开全部洞察（还有 {hiddenCount} 条）
          </summary>
          <div className="mt-1 space-y-1 text-[12px] text-ink-soft">
            {facts.slice(factsShown.length).map((fact, index) => {
              const stepId =
                "step_id" in fact && typeof fact.step_id === "string" ? fact.step_id : undefined;
              return (
                <p key={`fact-${index}`}>
                  · {fact.text}
                  <StepBadge stepId={stepId} onOpenStep={onOpenStep} />
                </p>
              );
            })}
            {hypotheses.slice(hypothesesShown.length).map((hypothesis, index) => (
              <p key={`hypothesis-${index}`}>
                · 推测：{hypothesis.text}
                {hypothesis.basis ? `（依据：${hypothesis.basis}）` : ""}
              </p>
            ))}
            {insight.caveats.slice(caveatsShown.length).map((caveat, index) => (
              <p key={`caveat-${index}`}>· 说明：{caveat}</p>
            ))}
          </div>
        </details>
      ) : null}

      {!compact && onAsk && insight.next_suggestions.length ? (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {insight.next_suggestions.map((suggestion, index) => (
            <button
              key={`${suggestion}-${index}`}
              type="button"
              onClick={() => onAsk(suggestion)}
              className="rounded-full border border-line bg-surface px-2.5 py-0.5 text-[12px] text-ink-soft transition-colors hover:border-primary-border hover:bg-primary-soft hover:text-primary"
            >
              继续：{suggestion}
            </button>
          ))}
        </div>
      ) : null}
      {!compact ? (
        <p className="mt-1.5 text-[11px] text-faint">
          {insight.generated_by === "mock"
            ? "由离线规则引擎生成"
            : insight.generated_by === "local"
              ? "本地生成（严格数据出境模式）"
              : `由 ${insight.generated_by} 生成`}
        </p>
      ) : null}
    </section>
  );
}
