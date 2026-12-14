"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { confirmProjectRelations, getProjectRelations } from "@/lib/api/client";
import { normalizeError } from "@/lib/api/errors";
import type { RelationSuggestion, UploadProject } from "@/lib/api/types";

export function ProjectRelationsDialog({
  project,
  onClose,
  onConfirmed,
}: {
  project: UploadProject | null;
  onClose: () => void;
  onConfirmed: (projectId: string) => void;
}) {
  const open = Boolean(project);
  const [primary, setPrimary] = useState("");
  const [tables, setTables] = useState<string[]>([]);
  const [suggestions, setSuggestions] = useState<RelationSuggestion[]>([]);
  const [selected, setSelected] = useState<Record<string, string>>({});
  const [joinTypes, setJoinTypes] = useState<Record<string, "left" | "inner">>({});
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!project) return;
    setPrimary(project.primary_table || project.files[0]?.table_name || "");
    setTables(project.files.map((file) => file.table_name));
    setSelected({});
    setJoinTypes({});
    setError("");
  }, [project]);

  useEffect(() => {
    if (!open || !project || !primary) return;
    let cancelled = false;
    setLoading(true);
    setError("");
    getProjectRelations(project.project_id, primary)
      .then((payload) => {
        if (cancelled) return;
        setTables(payload.tables);
        setSuggestions(payload.suggestions);
        const defaults: Record<string, string> = {};
        const types: Record<string, "left" | "inner"> = {};
        let selectedCount = 0;
        for (const table of payload.tables) {
          if (table === payload.primary_table) continue;
          const index = payload.suggestions.findIndex(
            (item) => item.right_table === table && item.eligible,
          );
          if (index >= 0 && selectedCount < 2) {
            defaults[table] = String(index);
            selectedCount += 1;
          }
          types[table] = "left";
        }
        setSelected(defaults);
        setJoinTypes(types);
      })
      .catch((err) => {
        if (!cancelled) setError(normalizeError(err).userMessage);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, project, primary]);

  async function confirm() {
    if (!project || !primary) return;
    setBusy(true);
    setError("");
    try {
      const relations = Object.entries(selected)
        .filter(([, value]) => value !== "")
        .map(([table, value]) => {
          const suggestion = suggestions[Number(value)];
          return {
            right_table: table,
            left_column: suggestion.left_column,
            right_column: suggestion.right_column,
            join_type: joinTypes[table] ?? "left",
          };
        })
        .filter((item) => item.left_column && item.right_column);
      await confirmProjectRelations(project.project_id, {
        primary_table: primary,
        relations,
      });
      onConfirmed(project.project_id);
    } catch (err) {
      setError(normalizeError(err).userMessage);
    } finally {
      setBusy(false);
    }
  }

  const otherTables = tables.filter((table) => table !== primary);
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="确认表关联"
      wide
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>取消</Button>
          <Button variant="primary" onClick={() => void confirm()} disabled={busy || loading || !primary}>
            {busy ? "正在建立视图…" : "确认并开始分析"}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <p className="text-[12.5px] text-muted">
          生成的只读视图名固定为 <code>upload</code>。基础表不会直接出现在分析上下文中；不选择的表不会参与关联。
          最多确认 2 个一跳关联，右侧键必须唯一且非空。
        </p>
        {project ? <p className="text-[12px] text-faint">项目：{project.name || project.project_id}</p> : null}
        {error ? (
          <p role="alert" className="rounded-lg bg-danger-soft px-3 py-2 text-[12.5px] text-danger">
            {error}
          </p>
        ) : null}
        <div>
          <label htmlFor="project-primary" className="mb-1 block text-[12px] font-semibold text-muted">
            主表
          </label>
          <select
            id="project-primary"
            value={primary}
            onChange={(event) => setPrimary(event.target.value)}
            disabled={busy || loading}
            className="min-h-10 w-full rounded-lg border border-line bg-white px-2.5 text-[13px]"
          >
            {tables.map((table) => (
              <option key={table} value={table}>{table}</option>
            ))}
          </select>
        </div>
        {loading ? <p className="text-[12.5px] text-muted">正在检查候选关联键…</p> : null}
        {otherTables.map((table) => {
          const candidates = suggestions
            .map((item, index) => ({ item, index }))
            .filter(({ item }) => item.right_table === table);
          const value = selected[table] ?? "";
          return (
            <div key={table} className="rounded-xl border border-line p-3">
              <div className="flex items-center gap-2">
                <p className="flex-1 text-[13px] font-semibold">{table}</p>
                <label htmlFor={`join-${table}`} className="sr-only">关联方式</label>
                <select
                  id={`join-${table}`}
                  value={joinTypes[table] ?? "left"}
                  disabled={busy || !value}
                  onChange={(event) =>
                    setJoinTypes((current) => ({
                      ...current,
                      [table]: event.target.value as "left" | "inner",
                    }))
                  }
                  className="rounded-lg border border-line bg-white px-2 py-1 text-[12px]"
                >
                  <option value="left">LEFT JOIN</option>
                  <option value="inner">INNER JOIN</option>
                </select>
              </div>
              <label htmlFor={`rel-${table}`} className="mt-2 block text-[11.5px] text-muted">
                关联键（右侧键必须唯一且非空）
              </label>
              <select
                id={`rel-${table}`}
                value={value}
                disabled={busy || loading}
                onChange={(event) =>
                  setSelected((current) => ({ ...current, [table]: event.target.value }))
                }
                className="mt-1 min-h-9 w-full rounded-lg border border-line bg-white px-2.5 text-[12.5px]"
              >
                <option value="">不关联这张表（仅主表分析）</option>
                {candidates.map(({ item, index }) => (
                  <option key={`${item.right_column}-${index}`} value={String(index)} disabled={!item.eligible}>
                    {item.left_column} → {item.right_column}
                    {item.eligible ? "" : `（不可用：${item.reason}）`}
                  </option>
                ))}
              </select>
              {candidates.length === 0 ? (
                <p className="mt-1.5 text-[11.5px] text-warning">没有同名字段候选；可以不关联，或换主表重试。</p>
              ) : null}
              {value ? (
                <p className="mt-1.5 text-[11.5px] text-faint">
                  右侧 {candidates.find(({ index }) => String(index) === value)?.item.total_rows ?? 0} 行，
                  空值 {candidates.find(({ index }) => String(index) === value)?.item.null_count ?? 0}，
                  重复 {candidates.find(({ index }) => String(index) === value)?.item.duplicate_count ?? 0}
                </p>
              ) : null}
            </div>
          );
        })}
        {otherTables.length === 0 ? (
          <p className="text-[12.5px] text-muted">项目只有一个表，无需关联；确认后直接开始分析。</p>
        ) : null}
        <p className="text-[11.5px] text-faint">
          确认后，若项目中已有术语、自定义口径、示例或看板卡片，将拒绝修改关联。空闲的旧会话会被关闭并失效。
        </p>
      </div>
    </Dialog>
  );
}
