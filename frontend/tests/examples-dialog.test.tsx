import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ExamplesDialog } from "@/features/workbench/components/examples-dialog";

const {
  approveExample,
  rejectExample,
  approvePlannerNote,
  rejectPlannerNote,
  updatePlannerNote,
} = vi.hoisted(() => ({
  approveExample: vi.fn(async (_id: string) => ({})),
  rejectExample: vi.fn(async (_id: string) => ({})),
  approvePlannerNote: vi.fn(async (_id: string) => ({})),
  rejectPlannerNote: vi.fn(async (_id: string) => ({})),
  updatePlannerNote: vi.fn(async (_id: string, _note: string) => ({})),
}));

vi.mock("@/lib/api/client", () => ({
  listExamples: vi.fn(async (params: { status?: string }) => ({
    examples: [
      {
        example_id: "ex1",
        dataset_id: "online_retail_ii",
        turn_id: "t1",
        question: "近 12 个月 GMV 月度趋势",
        spec: { intent: "trend" },
        status: params.status === "approved" ? "approved" : "pending",
        note: null,
      },
    ],
    count: 1,
  })),
  approveExample,
  rejectExample,
  listPlannerNotes: vi.fn(async () => ({
    notes: [
      {
        note_id: "pn1",
        dataset_id: "online_retail_ii",
        turn_id: "t2",
        question: "为什么 2011-04 的 GMV 下跌",
        reason: "repaired",
        error_code: "REPAIRED",
        error_message: "修正了时间范围",
        spec: { intent: "trend" },
        spec_role: "repaired_spec",
        failed_spec: { intent: "trend", time: { relative: "上个月" } },
        status: "pending",
        note: null,
      },
    ],
    count: 1,
  })),
  approvePlannerNote,
  rejectPlannerNote,
  updatePlannerNote,
}));

beforeEach(() => {
  HTMLDialogElement.prototype.showModal = vi.fn(function (this: HTMLDialogElement) {
    this.open = true;
  });
  HTMLDialogElement.prototype.close = vi.fn(function (this: HTMLDialogElement) {
    this.open = false;
  });
  approveExample.mockClear();
  rejectExample.mockClear();
  approvePlannerNote.mockClear();
  rejectPlannerNote.mockClear();
  updatePlannerNote.mockClear();
});

describe("ExamplesDialog", () => {
  it("shows pending examples and allows explicit approval", async () => {
    render(<ExamplesDialog open datasetId="online_retail_ii" onClose={() => {}} />);
    await waitFor(() => expect(screen.getByText("近 12 个月 GMV 月度趋势")).toBeInTheDocument());
    expect(screen.getAllByText(/待审核/).length).toBeGreaterThan(0);
    await userEvent.click(screen.getAllByRole("button", { name: "批准" })[0]);
    expect(approveExample).toHaveBeenCalledWith("ex1");
  });

  it("shows negative-memory reminders and requires explicit approval", async () => {
    render(<ExamplesDialog open datasetId="online_retail_ii" onClose={() => {}} />);
    await waitFor(() =>
      expect(screen.getByText("为什么 2011-04 的 GMV 下跌")).toBeInTheDocument(),
    );
    const promptSpy = vi.spyOn(window, "prompt").mockReturnValue("审核人补充说明");
    await userEvent.click(screen.getByRole("button", { name: "编辑说明" }));
    expect(updatePlannerNote).toHaveBeenCalledWith("pn1", "审核人补充说明");
    promptSpy.mockRestore();
    await userEvent.click(screen.getByRole("button", { name: "批准提醒" }));
    expect(approvePlannerNote).toHaveBeenCalledWith("pn1");
  });
});
