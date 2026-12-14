"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { approveExample, listExamples, rejectExample } from "@/lib/api/client";
import { normalizeError } from "@/lib/api/errors";
import type { ExampleItem } from "@/lib/api/types";

export function ExamplesDialog({
  open,
  datasetId,
  onClose,
}: {
  open: boolean;
  datasetId: string;
  onClose: () => void;
}) {
  const [examples, setExamples] = useState<ExampleItem[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function reload() {
    const pending = await listExamples({ datasetId });
    const approved = await listExamples({ datasetId, status: "approved" });
    const rejected = await listExamples({ datasetId, status: "rejected" });
    const merged = [...pending.examples, ...approved.examples, ...rejected.examples];
    const unique = new Map(merged.map((item) => [item.example_id, item]));
    setExamples(
      Array.from(unique.values()).sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? "")),
    );
  }

  useEffect(() => {
    if (!open) return;
    setError("");
    reload().catch((err) => setError(normalizeError(err).userMessage));
  }, [open, datasetId]);

  async function changeStatus(id: string, action: "approve" | "reject") {
    setBusy(true);
    setError("");
    try {
      if (action === "approve") await approveExample(id);
      else await rejectExample(id);
      await reload();
    } catch (err) {
      setError(normalizeError(err).userMessage);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Planner 示例库"
      wide
      footer={<Button onClick={onClose}>关闭</Button>}
    >
      <p className="mb-3 text-[12px] text-muted">
        点赞只代表洞察准确，不自动代表查询口径正确。示例默认是待审核状态；只有批准后才会用于后续规划检索。
      </p>
      {error ? (
        <p role="alert" className="mb-3 rounded-lg bg-warning-soft px-3 py-2 text-[12px] text-warning">
          {error}
        </p>
      ) : null}
      <div className="space-y-2">
        {examples.length === 0 ? (
          <p className="text-[12.5px] text-muted">还没有示例。对成功结果点赞后会生成候选。</p>
        ) : (
          examples.map((item) => (
            <div key={item.example_id} className="rounded-lg border border-line px-3 py-2">
              <div className="flex items-start gap-3">
                <div className="min-w-0 flex-1">
                  <p className="text-[12.5px] font-semibold">{item.question}</p>
                  <p className="mt-0.5 text-[11.5px] text-faint">
                    状态：{item.status === "pending" ? "待审核" : item.status === "approved" ? "已启用" : "已拒绝"}
                  </p>
                </div>
                {item.status !== "approved" ? (
                  <Button variant="ghost" disabled={busy} onClick={() => void changeStatus(item.example_id, "approve")}>
                    批准
                  </Button>
                ) : null}
                {item.status !== "rejected" ? (
                  <Button variant="ghost" disabled={busy} onClick={() => void changeStatus(item.example_id, "reject")}>
                    拒绝
                  </Button>
                ) : null}
              </div>
            </div>
          ))
        )}
      </div>
    </Dialog>
  );
}
