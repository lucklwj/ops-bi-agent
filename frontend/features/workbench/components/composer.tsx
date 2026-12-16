"use client";

import { Send, Square } from "lucide-react";
import { Button } from "@/components/ui/button";

export function Composer({
  value,
  busy,
  disabled,
  onChange,
  onSubmit,
  onStop,
}: {
  value: string;
  busy: boolean;
  disabled: boolean;
  onChange: (value: string) => void;
  onSubmit: () => void;
  onStop: () => void;
}) {
  return (
    <div className="sticky bottom-20 z-10 rounded-[20px] border border-line bg-surface shadow-[var(--shadow-float)] md:bottom-3">
      <div className="flex items-end gap-2 px-3.5 py-3">
        <label htmlFor="ask-input" className="sr-only">
          输入分析问题
        </label>
        <textarea
          id="ask-input"
          value={value}
          rows={1}
          disabled={disabled}
          placeholder={busy ? "正在分析…" : "用日常话提问，例如：近 12 个月 GMV 月度趋势"}
          aria-describedby="ask-hint"
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              onSubmit();
            }
          }}
          className="max-h-28 min-h-7 flex-1 resize-none border-0 bg-transparent px-1 py-1 text-[14.5px] leading-relaxed text-ink outline-none placeholder:text-faint disabled:opacity-60"
        />
        {busy ? (
          <Button variant="ghost" onClick={onStop} aria-label="停止等待（不会取消后端任务）">
            <Square aria-hidden className="h-3.5 w-3.5" />
            停止等待
          </Button>
        ) : null}
        <Button
          variant="primary"
          onClick={onSubmit}
          disabled={disabled || busy || !value.trim()}
          className="min-h-10 rounded-full px-4"
        >
          <Send aria-hidden className="h-3.5 w-3.5" />
          {busy ? "分析中" : "发送"}
        </Button>
      </div>
      <p id="ask-hint" className="px-3.5 pb-2 text-[11px] text-faint">
        Enter 发送 · Shift+Enter 换行 · 相对时间以数据锚点为准
      </p>
    </div>
  );
}
