"use client";

import { useEffect, useState } from "react";
import { ArrowUp } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { Dataset } from "@/lib/api/types";

const LAST_DATASET_KEY = "bi:last-dataset";

export function HomeAsk({
  datasets,
  busy,
  onAsk,
}: {
  datasets: Dataset[];
  busy?: boolean;
  onAsk: (dataset: Dataset, question: string) => void | Promise<void>;
}) {
  const ready = datasets.filter((dataset) => dataset.ready);
  const [selectedId, setSelectedId] = useState("");
  const [question, setQuestion] = useState("");

  useEffect(() => {
    setSelectedId((current) => {
      if (current && ready.some((dataset) => dataset.id === current)) return current;
      let stored = "";
      try {
        stored = window.localStorage.getItem(LAST_DATASET_KEY) ?? "";
      } catch {
        // Ignore storage failures; fall back to the first ready dataset.
      }
      const next = ready.find((dataset) => dataset.id === stored) ?? ready[0];
      return next?.id ?? "";
    });
  }, [ready]);

  const selected = ready.find((dataset) => dataset.id === selectedId) ?? null;
  const canSubmit = Boolean(selected && question.trim() && !busy);

  function selectDataset(id: string) {
    setSelectedId(id);
    try {
      window.localStorage.setItem(LAST_DATASET_KEY, id);
    } catch {
      // Ignore storage failures.
    }
  }

  function submit() {
    if (!canSubmit || !selected) return;
    const text = question.trim();
    setQuestion("");
    void onAsk(selected, text);
  }

  return (
    <section aria-label="开始一次数据分析" className="mx-auto w-full max-w-[820px]">
      <div className="mb-7 text-center">
        <h1 className="text-[30px] leading-tight font-semibold tracking-[-0.045em] text-ink sm:text-[34px]">
          今天想了解什么？
        </h1>
        <p className="mx-auto mt-2 max-w-[520px] text-[13.5px] leading-relaxed text-muted">
          选一个数据源，用日常语言提问。口径、SQL 和结果都可以展开核对。
        </p>
      </div>

      <div className="rounded-[20px] border border-line bg-surface p-3 shadow-[var(--shadow-float)]">
        <label htmlFor="home-question" className="sr-only">
          问一个关于数据的问题
        </label>
        <textarea
          id="home-question"
          value={question}
          rows={2}
          disabled={!selected || busy}
          placeholder={
            selected ? `关于「${selected.name}」，你想了解什么？` : "先选择一个可用的数据源"
          }
          onChange={(event) => setQuestion(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              submit();
            }
          }}
          className="max-h-32 min-h-[56px] w-full resize-none border-0 bg-transparent px-2 py-2 text-[15px] leading-relaxed text-ink outline-none placeholder:text-faint disabled:opacity-60"
        />
        <div className="flex flex-wrap items-center gap-2 px-1 pb-0.5">
          <label htmlFor="home-dataset" className="sr-only">
            选择分析数据集
          </label>
          <select
            id="home-dataset"
            value={selectedId}
            disabled={!ready.length || busy}
            onChange={(event) => selectDataset(event.target.value)}
            className="min-h-11 max-w-full rounded-[10px] border border-line bg-surface-muted px-2.5 text-[12px] text-ink-soft outline-none focus:border-primary md:min-h-9"
          >
            {ready.length === 0 ? <option value="">暂无可用数据源</option> : null}
            {ready.map((dataset) => (
              <option key={dataset.id} value={dataset.id}>
                {dataset.name}
              </option>
            ))}
          </select>
          <span className="hidden text-[11px] text-faint sm:inline">
            Enter 发送 · Shift+Enter 换行
          </span>
          <Button
            variant="primary"
            onClick={submit}
            disabled={!canSubmit}
            aria-label="开始分析"
            title="开始分析"
            className="ml-auto h-10 w-10 min-h-10 shrink-0 rounded-full px-0 md:h-10 md:min-h-10"
          >
            {busy ? (
              <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-white/40 border-t-white" />
            ) : (
              <ArrowUp aria-hidden className="h-4 w-4" />
            )}
          </Button>
        </div>
      </div>

      {selected?.questions.length ? (
        <div className="mx-auto mt-3 flex max-w-[760px] flex-wrap items-center justify-center gap-1.5">
          <span className="mr-1 text-[11.5px] text-faint">试试</span>
          {selected.questions.slice(0, 3).map((item) => (
            <button
              key={item.text}
              type="button"
              disabled={busy}
              onClick={() => {
                setQuestion("");
                void onAsk(selected, item.text);
              }}
              className="rounded-full border border-line bg-surface px-3 py-1 text-[12px] text-ink-soft transition-colors hover:border-primary-border hover:bg-primary-soft hover:text-primary disabled:opacity-55"
            >
              {item.text}
            </button>
          ))}
        </div>
      ) : null}
    </section>
  );
}
