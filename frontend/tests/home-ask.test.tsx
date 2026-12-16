import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HomeAsk } from "@/features/workbench/components/home-ask";
import type { Dataset } from "@/lib/api/types";

function dataset(overrides: Partial<Dataset> = {}): Dataset {
  return {
    id: "online_retail_ii",
    name: "电商交易流水",
    subtitle: "European retail transactions",
    table: "orders",
    views: [],
    rows: 1000,
    anchor: "2026-11-30",
    capabilities: {},
    time_field: "invoice_date",
    time_label: "下单时间",
    grain: "order",
    unit: "currency",
    source: "local",
    license: "test",
    ready: true,
    missing_reason: null,
    traps: [],
    columns: [],
    questions: [],
    metrics: [],
    ...overrides,
  };
}

describe("HomeAsk", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it("defaults to the first ready dataset and submits the question", async () => {
    const onAsk = vi.fn();
    render(
      <HomeAsk
        datasets={[
          dataset({ id: "missing", name: "未就绪数据", ready: false }),
          dataset(),
        ]}
        onAsk={onAsk}
      />,
    );

    await waitFor(() =>
      expect(screen.getByLabelText("选择分析数据集")).toHaveValue("online_retail_ii"),
    );

    const input = screen.getByLabelText("问一个关于数据的问题");
    await userEvent.type(input, "近 12 个月 GMV 月度趋势");
    await userEvent.click(screen.getByRole("button", { name: "开始分析" }));

    expect(onAsk).toHaveBeenCalledWith(expect.objectContaining({ id: "online_retail_ii" }), "近 12 个月 GMV 月度趋势");
    expect(input).toHaveValue("");
  });

  it("disables the start action when no dataset is ready", async () => {
    render(<HomeAsk datasets={[dataset({ ready: false })]} onAsk={() => {}} />);

    await waitFor(() =>
      expect(screen.getByRole("button", { name: "开始分析" })).toBeDisabled(),
    );
    expect(screen.getByLabelText("选择分析数据集")).toBeDisabled();
  });
});
