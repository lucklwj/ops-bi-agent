import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ExamplesDialog } from "@/features/workbench/components/examples-dialog";

const { approveExample, rejectExample } = vi.hoisted(() => ({
  approveExample: vi.fn(async (_id: string) => ({})),
  rejectExample: vi.fn(async (_id: string) => ({})),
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
});

describe("ExamplesDialog", () => {
  it("shows pending examples and allows explicit approval", async () => {
    render(<ExamplesDialog open datasetId="online_retail_ii" onClose={() => {}} />);
    await waitFor(() => expect(screen.getByText("近 12 个月 GMV 月度趋势")).toBeInTheDocument());
    expect(screen.getAllByText(/待审核/).length).toBeGreaterThan(0);
    await userEvent.click(screen.getAllByRole("button", { name: "批准" })[0]);
    expect(approveExample).toHaveBeenCalledWith("ex1");
  });
});
