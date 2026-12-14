"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import {
  confirmProjectRelations,
  getProjectRelations,
  previewProjectRelation,
} from "@/lib/api/client";
import { normalizeError } from "@/lib/api/errors";
import type {
  RelationColumn,
  RelationSuggestion,
  UploadProject,
} from "@/lib/api/types";

interface DraftRelation {
  left_column: string;
  right_column: string;
  join_type: "left" | "inner";
}

function blockedDiagnostic(reason: string): RelationSuggestion {
  return {
    left_table: "",
    left_column: "",
    right_table: "",
    right_column: "",
    left_type: null,
    right_type: null,
    eligible: false,
    reason,
    total_rows: 0,
    non_null: 0,
    unique: 0,
    null_count: 0,
    duplicate_count: 0,
  };
}

function optionLabel(column: RelationColumn): string {
  const label = column.label && column.label !== column.name ? `${column.label}（${column.name}）` : column.name;
  return `${label} · ${column.type}`;
}

export function ProjectRelationsDialog({
  open,
  project,
  onClose,
  onConfirmed,
}: {
  open: boolean;
  project: UploadProject | null;
  onClose: () => void;
  onConfirmed: (projectId: string) => void;
}) {
  const [primary, setPrimary] = useState("");
  const [tables, setTables] = useState<string[]>([]);
  const [columns, setColumns] = useState<Record<string, RelationColumn[]>>({});
  const [suggestions, setSuggestions] = useState<RelationSuggestion[]>([]);
  const [drafts, setDrafts] = useState<Record<string, DraftRelation>>({});
  const [diagnostics, setDiagnostics] = useState<Record<string, RelationSuggestion | null>>({});
  const [previewing, setPreviewing] = useState<Record<string, boolean>>({});
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const previewSeq = useRef<Record<string, number>>({});

  useEffect(() => {
    if (!project) return;
    setPrimary(project.primary_table || project.files[0]?.table_name || "");
    setTables(project.files.map((file) => file.table_name));
    setDrafts({});
    setDiagnostics({});
    setPreviewing({});
    setError("");
  }, [project]);

  useEffect(() => {
    if (!open || !project || !primary) return;
    let cancelled = false;
    previewSeq.current = {};
    setLoading(true);
    setError("");
    getProjectRelations(project.project_id, primary)
      .then((payload) => {
        if (cancelled) return;
        setTables(payload.tables);
        setColumns(payload.columns ?? {});
        setSuggestions(payload.suggestions ?? []);
        const nextDrafts: Record<string, DraftRelation> = {};
        const nextDiagnostics: Record<string, RelationSuggestion | null> = {};
        let selectedCount = 0;
        for (const table of payload.tables) {
          if (table === payload.primary_table) continue;
          const suggestion = (payload.suggestions ?? []).find(
            (item) => item.right_table === table && item.eligible,
          );
          if (suggestion && selectedCount < 2) {
            nextDrafts[table] = {
              left_column: suggestion.left_column,
              right_column: suggestion.right_column,
              join_type: "left",
            };
            nextDiagnostics[table] = suggestion;
            selectedCount += 1;
          }
        }
        setDrafts(nextDrafts);
        setDiagnostics(nextDiagnostics);
        setPreviewing({});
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

  async function runPreview(table: string, left: string, right: string) {
    if (!project) return;
    const seq = (previewSeq.current[table] ?? 0) + 1;
    previewSeq.current[table] = seq;
    setPreviewing((current) => ({ ...current, [table]: true }));
    try {
      const diagnostic = await previewProjectRelation(project.project_id, {
        primary_table: primary,
        left_column: left,
        right_column: right,
        right_table: table,
      });
      if (previewSeq.current[table] !== seq) return;
      setDiagnostics((current) => ({ ...current, [table]: diagnostic }));
    } catch (err) {
      if (previewSeq.current[table] !== seq) return;
      setDiagnostics((current) => ({
        ...current,
        [table]: blockedDiagnostic(normalizeError(err).userMessage),
      }));
    } finally {
      if (previewSeq.current[table] === seq) {
        setPreviewing((current) => ({ ...current, [table]: false }));
      }
    }
  }

  function updateDraft(table: string, patch: Partial<DraftRelation>) {
    const current = drafts[table] ?? { left_column: "", right_column: "", join_type: "left" as const };
    const next = { ...current, ...patch };
    setDrafts((all) => ({ ...all, [table]: next }));
    if (next.left_column && next.right_column) {
      void runPreview(table, next.left_column, next.right_column);
    } else {
      setDiagnostics((all) => ({ ...all, [table]: null }));
    }
  }

  function toggleTable(table: string) {
    setDrafts((all) => {
      if (table in all) {
        const next = { ...all };
        delete next[table];
        return next;
      }
      const suggestion = suggestions.find(
        (item) => item.right_table === table && item.eligible,
      );
      return {
        ...all,
        [table]: {
          left_column: suggestion?.left_column ?? "",
          right_column: suggestion?.right_column ?? "",
          join_type: "left",
        },
      };
    });
    if (table in drafts) {
      setDiagnostics((all) => ({ ...all, [table]: null }));
    } else {
      const suggestion = suggestions.find(
        (item) => item.right_table === table && item.eligible,
      );
      if (suggestion) setDiagnostics((all) => ({ ...all, [table]: suggestion }));
    }
  }

  async function confirm() {
    if (!project || !primary) return;
    setError("");
    const entries = Object.entries(drafts);
    if (entries.length > 2) {
      setError("最多确认 2 个一跳关联，请先移除多余的关联");
      return;
    }
    for (const [table, draft] of entries) {
      if (!draft.left_column || !draft.right_column) {
        setError(`请为 ${table} 选择左列和右列`);
        return;
      }
      if (previewing[table]) {
        setError(`正在校验 ${table} 的关联键，请稍候`);
        return;
      }
      const diagnostic = diagnostics[table];
      if (!diagnostic) {
        setError(`请等待 ${table} 的关联键校验完成`);
        return;
      }
      if (!diagnostic.eligible) {
        setError(`${table} 关联不可用：${diagnostic.reason}`);
        return;
      }
    }
    setBusy(true);
    try {
      const relations = entries.map(([table, draft]) => ({
        right_table: table,
        left_column: draft.left_column,
        right_column: draft.right_column,
        join_type: draft.join_type,
      }));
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
  const activeCount = Object.keys(drafts).length;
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
          const active = table in drafts;
          const draft = drafts[table];
          const diagnostic = diagnostics[table];
          const restricted = !active && activeCount >= 2;
          const recommendations = suggestions.filter(
            (item) => item.right_table === table && item.eligible,
          );
          return (
            <div key={table} className="rounded-xl border border-line p-3">
              <div className="flex items-center gap-2">
                <label className="flex flex-1 items-center gap-2 text-[13px] font-semibold">
                  <input
                    type="checkbox"
                    checked={active}
                    disabled={busy || loading || restricted}
                    onChange={() => toggleTable(table)}
                  />
                  {table}
                </label>
                <label htmlFor={`join-${table}`} className="sr-only">关联方式</label>
                <select
                  id={`join-${table}`}
                  value={draft?.join_type ?? "left"}
                  disabled={busy || !active}
                  onChange={(event) =>
                    updateDraft(table, { join_type: event.target.value as "left" | "inner" })
                  }
                  className="rounded-lg border border-line bg-white px-2 py-1 text-[12px]"
                >
                  <option value="left">LEFT JOIN</option>
                  <option value="inner">INNER JOIN</option>
                </select>
              </div>
              {restricted ? (
                <p className="mt-1.5 text-[11.5px] text-warning">最多确认 2 个关联；请先取消已有关系再选择这张表。</p>
              ) : null}
              {active && draft ? (
                <>
                  <div className="mt-2 grid gap-2 sm:grid-cols-2">
                    <div>
                      <label htmlFor={`left-${table}`} className="mb-1 block text-[11.5px] text-muted">
                        主表左键
                      </label>
                      <select
                        id={`left-${table}`}
                        value={draft.left_column}
                        disabled={busy || loading}
                        onChange={(event) =>
                          updateDraft(table, { left_column: event.target.value })
                        }
                        className="min-h-9 w-full rounded-lg border border-line bg-white px-2.5 text-[12.5px]"
                      >
                        <option value="">请选择左键</option>
                        {(columns[primary] ?? []).map((column) => (
                          <option key={column.name} value={column.name}>
                            {optionLabel(column)}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label htmlFor={`right-${table}`} className="mb-1 block text-[11.5px] text-muted">
                        关联表右键
                      </label>
                      <select
                        id={`right-${table}`}
                        value={draft.right_column}
                        disabled={busy || loading}
                        onChange={(event) =>
                          updateDraft(table, { right_column: event.target.value })
                        }
                        className="min-h-9 w-full rounded-lg border border-line bg-white px-2.5 text-[12.5px]"
                      >
                        <option value="">请选择右键</option>
                        {(columns[table] ?? []).map((column) => (
                          <option key={column.name} value={column.name}>
                            {optionLabel(column)}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>
                  {recommendations.length > 0 ? (
                    <p className="mt-1.5 text-[11.5px] text-faint">
                      推荐同名字段：{recommendations.slice(0, 2).map((item) => `${item.left_column} → ${item.right_column}`).join("、")}
                    </p>
                  ) : (
                    <p className="mt-1.5 text-[11.5px] text-warning">没有同名推荐；可以手动选择左右列。</p>
                  )}
                  {previewing[table] ? (
                    <p className="mt-1.5 text-[11.5px] text-muted">正在校验右侧键…</p>
                  ) : diagnostic ? (
                    diagnostic.eligible ? (
                      <p className="mt-1.5 text-[11.5px] text-faint">
                        右侧 {diagnostic.total_rows} 行，空值 {diagnostic.null_count}，重复 {diagnostic.duplicate_count}
                      </p>
                    ) : (
                      <p className="mt-1.5 text-[11.5px] text-danger">不可用：{diagnostic.reason}</p>
                    )
                  ) : null}
                </>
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
