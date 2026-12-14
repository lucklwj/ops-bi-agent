import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { InspectionPanel } from "@/features/workbench/components/inspection-panel";

vi.mock("@/lib/api/client", () => ({
  getInspection: vi.fn(async () => ({
    status: "ok",
    error: null,
    findings: [
      {
        id: "time_drop:gmv:2011-04",
        kind: "trend_drop",
        severity: "warning",
        title: "GMV 出现明显环比下降",
        detail: "2011-04 较上月下降约 20.0%",
        evidence: {},
        action: {
          type: "run_spec",
          title: "查看趋势",
          question: "近 12 个月 GMV 月度趋势",
          spec: { intent: "trend", source: "order_items", metrics: ["gmv"] },
        },
      },
      {
        id: "missing:customer_id",
        kind: "missing",
        severity: "warning",
        title: "字段客户ID 缺失率较高",
        detail: "约 22.8% 为空",
        evidence: {},
        action: { type: "show_profile", field: "customer_id", title: "查看字段概览" },
      },
    ],
  })),
  refreshInspection: vi.fn(async () => ({ status: "pending", findings: [], error: null })),
}));

describe("InspectionPanel", () => {
  it("lists findings and runs a pre-validated spec without asking the planner", async () => {
    const onAsk = vi.fn();
    const onShowProfile = vi.fn();
    render(
      <InspectionPanel
        datasetId="online_retail_ii"
        onAsk={onAsk}
        onShowProfile={onShowProfile}
      />,
    );
    await waitFor(() => expect(screen.getByText("GMV 出现明显环比下降")).toBeInTheDocument());
    await userEvent.click(screen.getByRole("button", { name: "查看趋势" }));
    expect(onAsk).toHaveBeenCalledWith(
      "近 12 个月 GMV 月度趋势",
      expect.objectContaining({ metrics: ["gmv"] }),
    );
    await userEvent.click(screen.getByRole("button", { name: "查看字段概览" }));
    expect(onShowProfile).toHaveBeenCalledWith("customer_id");
  });
});
