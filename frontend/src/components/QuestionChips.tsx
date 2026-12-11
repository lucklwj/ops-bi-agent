import type { QuestionCard } from "../lib/types";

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
    <div className="questions">
      {questions.map((question) => (
        <button
          key={question.text}
          className="question-chip"
          disabled={disabled}
          onClick={() => onAsk(question)}
        >
          {question.text}
        </button>
      ))}
    </div>
  );
}
