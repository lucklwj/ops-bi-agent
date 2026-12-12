"use client";

import { useCallback, useEffect, useState } from "react";
import { Download, Pin, RotateCw, Trash2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { ChartCard } from "@/features/workbench/components/chart-card";
import { InsightBlock } from "@/features/workbench/components/insight-block";
import { deleteCard, exportCardUrl, getBoards, refreshCard } from "@/lib/api/client";
import { normalizeError } from "@/lib/api/errors";
import type { BoardCard } from "@/lib/api/types";
import { relativeTime } from "@/lib/format";

type State = "loading" | "ready" | "failed";

export default function BoardPage() {
  const [state, setState] = useState<State>("loading");
  const [cards, setCards] = useState<BoardCard[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<BoardCard | null>(null);
  const [toast, setToast] = useState("");

  const load = useCallback(async () => {
    setState("loading");
    setError("");
    try {
      const payload = await getBoards();
      setCards(payload.cards);
      setState("ready");
    } catch (loadError) {
      setError(normalizeError(loadError).userMessage);
      setState("failed");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(""), 2400);
    return () => clearTimeout(timer);
  }, [toast]);

  async function refresh(card: BoardCard) {
    setBusy(card.card_id);
    try {
      const result = await refreshCard(card.card_id);
      setCards((current) =>
        current.map((item) =>
          item.card_id === card.card_id
            ? {
                ...item,
                sql: result.sql,
                chart: result.chart,
                result: { columns: result.columns, rows: result.rows },
                insight: null,
              }
            : item,
        ),
      );
      setToast("已按最新口径重算");
    } catch (refreshError) {
      setToast(`重算失败：${normalizeError(refreshError).userMessage}`);
    } finally {
      setBusy(null);
    }
  }

  async function confirmDelete() {
    if (!pendingDelete) return;
    try {
      await deleteCard(pendingDelete.card_id);
      setCards((current) => current.filter((item) => item.card_id !== pendingDelete.card_id));
      setToast("已删除卡片");
    } catch (deleteError) {
      setToast(`删除失败：${normalizeError(deleteError).userMessage}`);
    } finally {
      setPendingDelete(null);
    }
  }

  if (state === "loading") {
    return (
      <div className="space-y-4" aria-busy="true" aria-live="polite">
        <span className="sr-only">正在加载看板</span>
        <Skeleton className="h-6 w-40" />
        <div className="grid gap-4 xl:grid-cols-2">
          {[0, 1].map((index) => (
            <Card key={index} className="space-y-3 p-5">
              <Skeleton className="h-5 w-1/2" />
              <Skeleton className="h-48 w-full" />
            </Card>
          ))}
        </div>
      </div>
    );
  }

  if (state === "failed") {
    return <ErrorState title="看板加载失败" message={error} onRetry={() => void load()} />;
  }

  return (
    <div>
      <header className="mb-4 flex flex-wrap items-baseline gap-2.5">
        <h1 className="text-xl font-bold tracking-tight">分析看板</h1>
        <p className="text-[12.5px] text-muted">{cards.length} 张卡片 · 固定的是口径，可随时重算</p>
      </header>

      {cards.length === 0 ? (
        <Card>
          <EmptyState
            icon={<Pin aria-hidden className="h-5 w-5" />}
            title="看板还是空的"
            description="在工作台里把满意的图表点「固定到看板」，就会出现在这里。"
          />
        </Card>
      ) : (
        <div className="grid gap-4 xl:grid-cols-2">
          {cards.map((card) => (
            <Card key={card.card_id} className="overflow-hidden">
              <div className="flex items-center gap-2 border-b border-line px-4 py-2.5">
                <h2 className="text-[14px] font-semibold">{card.title}</h2>
                <span className="ml-auto text-[11.5px] text-faint">
                  {card.dataset_name ?? card.dataset_id} · {relativeTime(card.created_at)}
                </span>
              </div>
              <div className="px-4 py-3">
                {card.chart && card.result ? (
                  <ChartCard
                    chart={card.chart}
                    columns={card.result.columns}
                    rows={card.result.rows}
                    hideTitle={card.chart.title === card.title}
                  />
                ) : (
                  <p className="py-8 text-center text-sm text-muted">缺少数据快照，请点「按最新口径重算」。</p>
                )}
                {card.insight ? <InsightBlock insight={card.insight} compact /> : null}
              </div>
              <div className="flex flex-wrap items-center gap-2 border-t border-line bg-surface-muted px-4 py-2.5">
                <Button onClick={() => void refresh(card)} disabled={busy === card.card_id}>
                  <RotateCw aria-hidden className="h-3.5 w-3.5" />
                  {busy === card.card_id ? "重算中…" : "按最新口径重算"}
                </Button>
                <a
                  href={exportCardUrl(card.card_id)}
                  className="inline-flex min-h-11 items-center gap-1.5 rounded-lg border border-line bg-surface px-3 text-[13px] font-semibold text-ink-soft hover:border-[#bfd3fb] hover:text-primary md:min-h-9"
                >
                  <Download aria-hidden className="h-3.5 w-3.5" />
                  导出简报
                </a>
                <span className="flex-1" />
                <Button variant="danger" onClick={() => setPendingDelete(card)}>
                  <Trash2 aria-hidden className="h-3.5 w-3.5" />
                  删除
                </Button>
              </div>
            </Card>
          ))}
        </div>
      )}

      <Dialog
        open={Boolean(pendingDelete)}
        onClose={() => setPendingDelete(null)}
        title="删除看板卡片"
        footer={
          <>
            <Button onClick={() => setPendingDelete(null)}>保留</Button>
            <Button variant="danger" onClick={() => void confirmDelete()}>
              确认删除
            </Button>
          </>
        }
      >
        <p className="text-[13px] text-ink-soft">
          将删除卡片「{pendingDelete?.title}」。删除后不可撤销，但不会影响原始分析记录。
        </p>
      </Dialog>

      {toast ? (
        <p
          role="status"
          className="fixed bottom-20 left-1/2 z-50 -translate-x-1/2 rounded-full bg-ink px-4 py-2 text-[12.5px] text-slate-100 shadow-lg md:bottom-8"
        >
          {toast}
        </p>
      ) : null}

      {cards.length ? (
        <p className="mt-4 flex items-center gap-1.5 text-[11.5px] text-faint">
          <Badge tone="primary">提示</Badge>
          固定的卡片保存的是 QuerySpec，所以重算永远按最新口径执行。
        </p>
      ) : null}
    </div>
  );
}
