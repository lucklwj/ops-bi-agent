import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SemanticsDialog } from "@/features/workbench/components/semantics-dialog";
import type { Dataset } from "@/lib/api/types";

const { createCustomMetric } = vi.hoisted(() => ({
  createCustomMetric: vi.fn(async (_datasetId: string, _payload: Record<string, unknown>) => ({
    metric_id: "custom_net",
    dataset_id: "up_12345678",
    name: "净 GMV",
    source: "upload",
    formula: {},
    format: "currency",
    default_chart: "kpi",
    caveats: [],
    synonyms: [],
  })),
}));

vi.mock("@/lib/api/client", () => ({
  getSemantics: vi.fn(async () => ({ terms: [], custom_metrics: [] })),
  createTerm: vi.fn(),
  deleteTerm: vi.fn(),
  createCustomMetric,
  deleteCustomMetric: vi.fn(),
}));

const dataset: Dataset = {
  id: "up_12345678",
  name: "orders.csv",
  subtitle: "上传文件",
  table: "upload",
  views: [],
  rows: 2,
  anchor: "2026-01-02",
  capabilities: {},
  time_field: "日期",
  time_label: "时间字段",
  grain: "一行一条记录",
  unit: "",
  source: "upload",
  license: "",
  ready: true,
  missing_reason: null,
  traps: [],
  columns: [
    { name: "日期", label: "日期", type: "DATE", null_ratio: 0, distinct: 2, samples: [], is_constant: false },
    { name: "实付金额", label: "实付金额", type: "DOUBLE", null_ratio: 0, distinct: 2, samples: [], is_constant: false },
    { name: "退款", label: "退款", type: "DOUBLE", null_ratio: 0, distinct: 2, samples: [], is_constant: false },
  ],
  questions: [],
  metrics: [{ id: "rows", name: "行数", format: "integer", expression: "COUNT(*)", caveats: [], source: "upload", default_chart: "kpi" }],
};

beforeEach(() => {
  HTMLDialogElement.prototype.showModal = vi.fn(function (this: HTMLDialogElement) {
    this.open = true;
  });
  HTMLDialogElement.prototype.close = vi.fn(function (this: HTMLDialogElement) {
    this.open = false;
  });
  createCustomMetric.mockClear();
});

describe("SemanticsDialog", () => {
  it("builds a restricted upload formula instead of accepting raw SQL", async () => {
    render(
      <SemanticsDialog
        open
        dataset={dataset}
        onClose={() => {}}
        onChanged={() => {}}
      />,
    );
    await waitFor(() => expect(screen.getByText("业务术语与口径")).toBeInTheDocument());
    await userEvent.type(screen.getByLabelText("自定义指标名称"), "净 GMV");
    await userEvent.click(screen.getByRole("button", { name: "添加口径" }));
    expect(createCustomMetric).toHaveBeenCalledOnce();
    expect(createCustomMetric.mock.calls[0][1]).toMatchObject({
      name: "净 GMV",
      formula: {
        op: "sub",
        left: { agg: "sum", field: "实付金额" },
        right: { agg: "sum", field: "退款" },
      },
    });
  });
});
