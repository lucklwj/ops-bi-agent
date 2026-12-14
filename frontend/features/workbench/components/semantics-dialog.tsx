"use client";

import { useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import {
  createCustomMetric,
  createTerm,
  deleteCustomMetric,
  deleteTerm,
  getSemantics,
} from "@/lib/api/client";
import { normalizeError } from "@/lib/api/errors";
import type { Dataset, SemanticsPayload } from "@/lib/api/types";

const NUMERIC = /(int|bigint|integer|float|double|decimal|numeric)/i;

export function SemanticsDialog({
  open,
  dataset,
  onClose,
  onChanged,
}: {
  open: boolean;
  dataset: Dataset;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [semantics, setSemantics] = useState<SemanticsPayload>({ terms: [], custom_metrics: [] });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [term, setTerm] = useState("");
  const [definition, setDefinition] = useState("");
  const [metricId, setMetricId] = useState("");
  const [metricName, setMetricName] = useState("");
  const [op, setOp] = useState<"add" | "sub" | "mul" | "div">("sub");
  const [leftField, setLeftField] = useState("");
  const [rightField, setRightField] = useState("");
  const numericColumns = useMemo(
    () => dataset.columns.filter((column) => NUMERIC.test(column.type || "")),
    [dataset.columns],
  );
  const canCustomMetric = dataset.id.startsWith("up_");

  useEffect(() => {
    if (!open) return;
    setError("");
    getSemantics(dataset.id)
      .then(setSemantics)
      .catch((err) => setError(normalizeError(err).userMessage));
  }, [open, dataset.id]);

  useEffect(() => {
    if (!leftField && numericColumns[0]) setLeftField(numericColumns[0].name);
    if (!rightField && numericColumns[1]) setRightField(numericColumns[1].name);
  }, [leftField, rightField, numericColumns]);

  async function reload() {
    const payload = await getSemantics(dataset.id);
    setSemantics(payload);
    onChanged();
  }

  async function addTerm() {
    setBusy(true);
    setError("");
    try {
      await createTerm(dataset.id, {
        term,
        definition,
        metric_id: metricId || null,
      });
      setTerm("");
      setDefinition("");
      setMetricId("");
      await reload();
    } catch (err) {
      setError(normalizeError(err).userMessage);
    } finally {
      setBusy(false);
    }
  }

  async function removeTerm(termId: string) {
    setBusy(true);
    try {
      await deleteTerm(dataset.id, termId);
      await reload();
    } catch (err) {
      setError(normalizeError(err).userMessage);
    } finally {
      setBusy(false);
    }
  }

  async function addMetric() {
    if (!metricName.trim() || !leftField || !rightField) {
      setError("请填写指标名称并选择两个数值字段");
      return;
    }
    setBusy(true);
    setError("");
    try {
      await createCustomMetric(dataset.id, {
        name: metricName,
        formula: {
          op,
          left: { agg: "sum", field: leftField },
          right: { agg: "sum", field: rightField },
        },
        format: "currency",
        default_chart: "kpi",
      });
      setMetricName("");
      await reload();
    } catch (err) {
      setError(normalizeError(err).userMessage);
    } finally {
      setBusy(false);
    }
  }

  async function removeMetric(metric: string) {
    setBusy(true);
    try {
      await deleteCustomMetric(dataset.id, metric);
      await reload();
    } catch (err) {
      setError(normalizeError(err).userMessage);
    } finally {
      setBusy(false);
    }
  }

  const metrics = [
    ...dataset.metrics.map((item) => ({ id: item.id, name: item.name, custom: false })),
    ...semantics.custom_metrics.map((item) => ({
      id: item.metric_id,
      name: item.name,
      custom: true,
    })),
  ];

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="业务术语与口径"
      wide
      footer={<Button onClick={onClose}>关闭</Button>}
    >
      <div className="space-y-4">
        <p className="text-[12px] text-muted">
          术语和自定义口径只对当前工作区生效。公式不是 SQL，只支持对上传数据集做受限的聚合运算。
        </p>
        {error ? (
          <p role="alert" className="rounded-lg bg-danger-soft px-3 py-2 text-[12px] text-danger">
            {error}
          </p>
        ) : null}

        <section>
          <h3 className="mb-2 text-[13px] font-semibold">业务术语</h3>
          <div className="space-y-1.5">
            {semantics.terms.length === 0 ? (
              <p className="text-[12px] text-muted">还没有术语。</p>
            ) : (
              semantics.terms.map((item) => (
                <div key={item.term_id} className="flex items-start gap-2 rounded-lg border border-line px-3 py-2">
                  <div className="min-w-0 flex-1">
                    <p className="text-[12.5px] font-semibold">{item.term}</p>
                    <p className="text-[12px] text-muted">{item.definition}</p>
                    {item.metric_id ? (
                      <p className="mt-0.5 font-mono text-[11px] text-faint">指标：{item.metric_id}</p>
                    ) : null}
                  </div>
                  <Button variant="ghost" disabled={busy} onClick={() => void removeTerm(item.term_id)}>
                    删除
                  </Button>
                </div>
              ))
            )}
          </div>
          <div className="mt-2 grid gap-2 rounded-xl border border-line bg-surface-muted p-3 md:grid-cols-2">
            <input
              aria-label="术语"
              placeholder="术语，例如：净 GMV"
              value={term}
              maxLength={60}
              onChange={(event) => setTerm(event.target.value)}
              className="rounded-lg border border-line bg-white px-2.5 py-1.5 text-[12.5px]"
            />
            <select
              aria-label="关联指标"
              value={metricId}
              onChange={(event) => setMetricId(event.target.value)}
              className="rounded-lg border border-line bg-white px-2.5 py-1.5 text-[12.5px]"
            >
              <option value="">只作为术语定义</option>
              {metrics.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}（{item.id}）
                </option>
              ))}
            </select>
            <input
              aria-label="术语定义"
              placeholder="口径定义，例如：实付金额减退款"
              value={definition}
              maxLength={300}
              onChange={(event) => setDefinition(event.target.value)}
              className="rounded-lg border border-line bg-white px-2.5 py-1.5 text-[12.5px] md:col-span-2"
            />
            <Button
              variant="primary"
              disabled={busy || !term.trim() || !definition.trim()}
              onClick={() => void addTerm()}
            >
              添加术语
            </Button>
          </div>
        </section>

        {canCustomMetric ? (
          <section>
            <h3 className="mb-2 text-[13px] font-semibold">自定义口径（上传数据）</h3>
            <div className="space-y-1.5">
              {semantics.custom_metrics.map((item) => (
                <div key={item.metric_id} className="flex items-center gap-2 rounded-lg border border-line px-3 py-2">
                  <div className="min-w-0 flex-1">
                    <p className="text-[12.5px] font-semibold">{item.name}</p>
                    <p className="font-mono text-[11px] text-faint">{item.metric_id}</p>
                  </div>
                  <Button variant="ghost" disabled={busy} onClick={() => void removeMetric(item.metric_id)}>
                    删除
                  </Button>
                </div>
              ))}
            </div>
            <div className="mt-2 grid gap-2 rounded-xl border border-line bg-surface-muted p-3 md:grid-cols-4">
              <input
                aria-label="自定义指标名称"
                placeholder="指标名称"
                value={metricName}
                maxLength={60}
                onChange={(event) => setMetricName(event.target.value)}
                className="rounded-lg border border-line bg-white px-2.5 py-1.5 text-[12.5px] md:col-span-2"
              />
              <select
                aria-label="公式运算"
                value={op}
                onChange={(event) => setOp(event.target.value as typeof op)}
                className="rounded-lg border border-line bg-white px-2.5 py-1.5 text-[12.5px]"
              >
                <option value="sub">减</option>
                <option value="add">加</option>
                <option value="mul">乘</option>
                <option value="div">除</option>
              </select>
              <span className="self-center text-[11.5px] text-muted">SUM(字段)</span>
              <select
                aria-label="左侧汇总字段"
                value={leftField}
                onChange={(event) => setLeftField(event.target.value)}
                className="rounded-lg border border-line bg-white px-2.5 py-1.5 text-[12.5px]"
              >
                {numericColumns.map((column) => (
                  <option key={column.name} value={column.name}>
                    {column.label || column.name}
                  </option>
                ))}
              </select>
              <select
                aria-label="右侧汇总字段"
                value={rightField}
                onChange={(event) => setRightField(event.target.value)}
                className="rounded-lg border border-line bg-white px-2.5 py-1.5 text-[12.5px]"
              >
                {numericColumns.map((column) => (
                  <option key={column.name} value={column.name}>
                    {column.label || column.name}
                  </option>
                ))}
              </select>
              <Button variant="primary" disabled={busy} onClick={() => void addMetric()}>
                添加口径
              </Button>
            </div>
          </section>
        ) : null}
      </div>
    </Dialog>
  );
}
