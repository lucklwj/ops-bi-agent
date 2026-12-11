import { useEffect, useState } from "react";
import { ChartCard } from "../components/ChartCard";
import { deleteCard, exportCardUrl, fetchBoards, refreshCard } from "../lib/api";
import { relativeTime } from "../lib/format";
import type { BoardCard } from "../lib/types";

export function Board() {
  const [cards, setCards] = useState<BoardCard[]>([]);
  const [loading, setLoading] = useState(true);
  const [toast, setToast] = useState("");
  const [busy, setBusy] = useState<string | null>(null);

  async function load() {
    try {
      const payload = await fetchBoards();
      setCards(payload.cards);
    } catch (error) {
      setToast(`加载看板失败：${(error as Error).message}`);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
  }, []);

  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(""), 2200);
    return () => clearTimeout(timer);
  }, [toast]);

  async function refresh(card: BoardCard) {
    setBusy(card.card_id);
    try {
      const result = await refreshCard(card.card_id);
      setCards((current) =>
        current.map((item) =>
          item.card_id === card.card_id
            ? { ...item, result: { columns: result.columns, rows: result.rows } }
            : item,
        ),
      );
      setToast("已按最新口径重算");
    } catch (error) {
      setToast(`重算失败：${(error as Error).message}`);
    } finally {
      setBusy(null);
    }
  }

  async function remove(card: BoardCard) {
    if (!window.confirm(`删除看板卡片「${card.title}」？删除后不可撤销。`)) return;
    try {
      await deleteCard(card.card_id);
      setCards((current) => current.filter((item) => item.card_id !== card.card_id));
    } catch (error) {
      setToast(`删除失败：${(error as Error).message}`);
    }
  }

  if (loading) {
    return <div className="empty-state">加载看板…</div>;
  }

  if (!cards.length) {
    return (
      <div className="empty-state">
        <div>
          <div className="empty-icon">★</div>
          <div style={{ fontWeight: 600, color: "var(--ink)" }}>看板还是空的</div>
          <div style={{ marginTop: 4 }}>在工作台里把满意的图表点「固定到看板」，就会出现在这里。</div>
        </div>
      </div>
    );
  }

  return (
    <div>
      <div style={{ display: "flex", alignItems: "baseline", gap: 10, marginBottom: 16 }}>
        <h2 style={{ margin: 0, fontSize: 20 }}>分析看板</h2>
        <span style={{ color: "var(--muted)", fontSize: 12.5 }}>{cards.length} 张卡片 · 固定的是口径，可随时重算</span>
      </div>
      <div className="board-grid">
        {cards.map((card) => (
          <div className="card" key={card.card_id}>
            <div className="card-head">
              <h3>{card.title}</h3>
              <span className="meta">
                {card.dataset_name} · {relativeTime(card.created_at)}
              </span>
            </div>
            <div className="card-body">
              {card.result ? (
                <ChartCard
                  chart={card.chart}
                  columns={card.result.columns}
                  rows={card.result.rows}
                  hideTitle={card.chart.title === card.title}
                />
              ) : (
                <div className="empty-state">缺少数据快照，请重算</div>
              )}
              {card.insight?.headline ? (
                <div style={{ marginTop: 8, color: "var(--ink-2)", fontSize: 13 }}>{card.insight.headline}</div>
              ) : null}
            </div>
            <div className="card-actions">
              <button className="btn" onClick={() => refresh(card)} disabled={busy === card.card_id}>
                {busy === card.card_id ? "重算中…" : "按最新口径重算"}
              </button>
              <a className="btn" href={exportCardUrl(card.card_id)}>
                导出简报
              </a>
              <span style={{ flex: 1 }} />
              <button className="btn ghost" onClick={() => remove(card)}>
                删除
              </button>
            </div>
          </div>
        ))}
      </div>
      {toast ? <div className="toast">{toast}</div> : null}
    </div>
  );
}
