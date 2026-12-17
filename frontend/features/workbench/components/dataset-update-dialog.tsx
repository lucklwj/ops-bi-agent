"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { getUpdateTargets, uploadDatasetUpdate } from "@/lib/api/client";
import { normalizeError } from "@/lib/api/errors";
import type { Dataset, DatasetUpdate, UpdateTargets } from "@/lib/api/types";

interface UpdateEntry {
  file: File;
  target_table: string;
  mode: "overwrite" | "append" | "upsert";
  key_columns: string[];
}

export function DatasetUpdateDialog({
  dataset,
  open,
  onClose,
  onUpdated,
}: {
  dataset: Dataset | null;
  open: boolean;
  onClose: () => void;
  onUpdated: (update: DatasetUpdate) => void;
}) {
  const [targets, setTargets] = useState<UpdateTargets | null>(null);
  const [entries, setEntries] = useState<UpdateEntry[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open || !dataset) return;
    setError("");
    setEntries([]);
    getUpdateTargets(dataset.id)
      .then(setTargets)
      .catch((err) => setError(normalizeError(err).userMessage));
  }, [open, dataset]);

  function addFiles(files: FileList | null) {
    if (!files || !targets) return;
    const list = Array.from(files);
    // 单表数据集只有一个目标表，一次只接受一个文件；多选会被覆盖成同一张表。
    const accepted = targets.kind === "single" ? list.slice(0, 1) : list;
    if (!accepted.length) return;
    const incoming = accepted.map((file, index) => ({
      file,
      target_table: targets.targets[Math.min(index, targets.targets.length - 1)]?.table ?? "",
      mode: "overwrite" as const,
      key_columns: [] as string[],
    }));
    setEntries((current) =>
      targets.kind === "single" ? incoming : [...current, ...incoming],
    );
  }

  function updateEntry(index: number, patch: Partial<UpdateEntry>) {
    setEntries((current) => current.map((item, i) => (i === index ? { ...item, ...patch } : item)));
  }

  async function submit() {
    if (!dataset || !entries.length) return;
    if (entries.some((item) => !item.target_table)) {
      setError("请为每个文件选择目标表");
      return;
    }
    if (entries.some((item) => item.mode === "upsert" && !item.key_columns.length)) {
      setError("upsert 需要为每个文件选择主键列");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const update = await uploadDatasetUpdate(
        dataset.id,
        entries.map((item) => ({
          file: item.file,
          target_table: item.target_table,
          mode: item.mode,
          key_columns: item.key_columns,
        })),
      );
      onUpdated(update);
      onClose();
    } catch (err) {
      setError(normalizeError(err).userMessage);
    } finally {
      setBusy(false);
    }
  }

  const target = targets?.targets.find((item) => item.table === entries[0]?.target_table);
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="更新数据集"
      wide
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>取消</Button>
          <Button variant="primary" onClick={() => void submit()} disabled={busy || !entries.length}>
            {busy ? "正在更新…" : "开始更新"}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {targets ? (
          targets.kind === "single" ? (
            <p className="text-[12.5px] text-muted">
              「更新数据」只替换或追加当前表的数据，新文件的列必须与当前表完全一致。要关联多张表做跨表分析，请关闭本窗口，在数据源页的上传区一次选中多张表，系统会创建多表项目。
            </p>
          ) : (
            <p className="text-[12.5px] text-muted">
              数据结构必须与目标表一致。更新保留现有数据集地址、业务术语、自定义指标、示例库、看板卡片和项目关联；可为每张表各选一个文件。
            </p>
          )
        ) : (
          <p className="text-[12.5px] text-muted">正在读取可更新表…</p>
        )}
        {error ? (
          <p role="alert" className="rounded-lg bg-danger-soft px-3 py-2 text-[12.5px] text-danger">{error}</p>
        ) : null}
        {targets && targets.targets.length > 0 ? (
          <>
            <div className="flex items-center gap-2">
              <label htmlFor="update-files" className="text-[12px] font-semibold text-muted">选择新数据文件</label>
              <input
                id="update-files"
                type="file"
                multiple={targets.kind !== "single"}
                accept=".csv,.tsv,.txt,.xlsx,.xls"
                onChange={(event) => {
                  addFiles(event.target.files);
                  if (event.target) event.target.value = "";
                }}
                disabled={busy}
                className="text-[12px]"
              />
            </div>
            {targets.kind === "single" && targets.targets[0] ? (
              <p className="text-[11.5px] text-faint">
                当前表列：{targets.targets[0].columns.slice(0, 12).map((column) => column.name).join("、") || "（无）"}
                {targets.targets[0].columns.length > 12 ? " …" : ""}
              </p>
            ) : null}
            {entries.map((entry, index) => {
              const selectedTarget = targets.targets.find((item) => item.table === entry.target_table);
              return (
                <div key={`${entry.file.name}-${index}`} className="rounded-xl border border-line p-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="min-w-0 flex-1 truncate text-[12.5px] font-semibold">{entry.file.name}</span>
                    <Button onClick={() => setEntries((current) => current.filter((_, i) => i !== index))} disabled={busy}>
                      移除
                    </Button>
                  </div>
                  <div className="mt-2 grid gap-2 sm:grid-cols-2">
                    <div>
                      <label htmlFor={`update-target-${index}`} className="mb-1 block text-[11.5px] text-muted">目标表</label>
                      <select
                        id={`update-target-${index}`}
                        value={entry.target_table}
                        onChange={(event) => updateEntry(index, { target_table: event.target.value, key_columns: [] })}
                        disabled={busy || targets.kind === "single"}
                        className="min-h-9 w-full rounded-lg border border-line bg-white px-2 text-[12.5px]"
                      >
                        {targets.targets.map((item) => (
                          <option key={item.table} value={item.table}>{item.table}（{item.rows} 行）</option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label htmlFor={`update-mode-${index}`} className="mb-1 block text-[11.5px] text-muted">更新方式</label>
                      <select
                        id={`update-mode-${index}`}
                        value={entry.mode}
                        onChange={(event) => updateEntry(index, { mode: event.target.value as UpdateEntry["mode"] })}
                        disabled={busy}
                        className="min-h-9 w-full rounded-lg border border-line bg-white px-2 text-[12.5px]"
                      >
                        <option value="overwrite">覆盖</option>
                        <option value="append">追加</option>
                        <option value="upsert">按主键去重追加</option>
                      </select>
                    </div>
                  </div>
                  {selectedTarget ? (
                    <p className="mt-1.5 text-[11.5px] text-faint">
                      列：{selectedTarget.columns.slice(0, 8).map((column) => column.name).join("、")}
                      {selectedTarget.columns.length > 8 ? " …" : ""}
                    </p>
                  ) : null}
                  {entry.mode === "upsert" ? (
                    <div className="mt-2">
                      <label htmlFor={`update-keys-${index}`} className="mb-1 block text-[11.5px] text-muted">
                        主键列（可多选）
                      </label>
                      <select
                        id={`update-keys-${index}`}
                        multiple
                        value={entry.key_columns}
                        onChange={(event) =>
                          updateEntry(index, {
                            key_columns: Array.from(event.target.selectedOptions).map((option) => option.value),
                          })
                        }
                        disabled={busy}
                        className="min-h-20 w-full rounded-lg border border-line bg-white px-2 py-1 text-[12.5px]"
                      >
                        {(selectedTarget?.columns || []).map((column) => (
                          <option key={column.name} value={column.name}>{column.name}</option>
                        ))}
                      </select>
                    </div>
                  ) : null}
                </div>
              );
            })}
            {entries.length === 0 ? (
              <p className="text-[12px] text-muted">尚未选择文件。单表数据集只需一个文件；多表项目可为每张目标表各选一个文件。</p>
            ) : null}
            {target && entries[0].mode === "overwrite" ? (
              <p className="text-[11.5px] text-warning">覆盖会替换目标表全部行，但不会删除术语、看板卡片或项目关系。</p>
            ) : null}
          </>
        ) : null}
      </div>
    </Dialog>
  );
}
