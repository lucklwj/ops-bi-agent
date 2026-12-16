"use client";

import type { QuestionCard } from "@/lib/api/types";

export function QuestionChips({
  questions,
  disabled,
  onAsk,
}: {
  questions: QuestionCard[];
  disabled?: boolean;
  onAsk: (question: QuestionCard) => void;
}) {
  if (!questions.length) return null;
  return (
    <div className="flex flex-col gap-1.5 px-4 pb-4">
      {questions.map((question) => (
        <button
          key={question.text}
          type="button"
          disabled={disabled}
          onClick={() => onAsk(question)}
          className="min-h-9 rounded-lg border border-line bg-surface-muted px-2.5 py-1.5 text-left text-[12.5px] text-ink-soft transition-colors hover:border-primary-border hover:bg-primary-soft hover:text-primary disabled:opacity-55"
        >
          {question.text}
        </button>
      ))}
    </div>
  );
}
