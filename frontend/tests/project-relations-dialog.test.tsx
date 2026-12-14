import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ProjectRelationsDialog } from "@/features/workbench/components/project-relations-dialog";
import type { UploadProject } from "@/lib/api/types";

const { getProjectRelations, confirmProjectRelations } = vi.hoisted(() => ({
  getProjectRelations: vi.fn(async () => ({
    primary_table: "orders",
    tables: ["orders", "customers"],
    suggestions: [
      {
        left_table: "orders",
        left_column: "customer_id",
        right_table: "customers",
        right_column: "customer_id",
        left_type: "BIGINT",
        right_type: "BIGINT",
        eligible: true,
        reason: "",
        total_rows: 2,
        non_null: 2,
        unique: 2,
        null_count: 0,
        duplicate_count: 0,
      },
    ],
  })),
  confirmProjectRelations: vi.fn(async () => ({})),
}));

vi.mock("@/lib/api/client", () => ({
  getProjectRelations,
  confirmProjectRelations,
}));

const project: UploadProject = {
  project_id: "up_12345678",
  name: "订单项目",
  status: "ok",
  files: [
    { file_id: "fl_11111111", filename: "orders.csv", table_name: "orders", status: "ready", rows: 2, error: null },
    { file_id: "fl_22222222", filename: "customers.csv", table_name: "customers", status: "ready", rows: 2, error: null },
  ],
  primary_table: "orders",
  relations_confirmed: false,
  needs_relations: true,
  error: null,
};

beforeEach(() => {
  HTMLDialogElement.prototype.showModal = vi.fn(function (this: HTMLDialogElement) {
    this.open = true;
  });
  HTMLDialogElement.prototype.close = vi.fn(function (this: HTMLDialogElement) {
    this.open = false;
  });
  getProjectRelations.mockClear();
  confirmProjectRelations.mockClear();
});

describe("ProjectRelationsDialog", () => {
  it("preselects an eligible same-name candidate and submits the confirmed view", async () => {
    const confirmed = vi.fn();
    render(
      <ProjectRelationsDialog
        project={project}
        onClose={() => {}}
        onConfirmed={confirmed}
      />,
    );
    await waitFor(() => expect(getProjectRelations).toHaveBeenCalledWith("up_12345678", "orders"));
    expect(await screen.findByText("确认表关联")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "确认并开始分析" }));
    await waitFor(() => expect(confirmProjectRelations).toHaveBeenCalledOnce());
    expect(confirmProjectRelations).toHaveBeenCalledWith("up_12345678", {
      primary_table: "orders",
      relations: [
        {
          right_table: "customers",
          left_column: "customer_id",
          right_column: "customer_id",
          join_type: "left",
        },
      ],
    });
    expect(confirmed).toHaveBeenCalledWith("up_12345678");
  });

  it("shows key diagnostics for an ineligible candidate", async () => {
    getProjectRelations.mockResolvedValueOnce({
      primary_table: "orders",
      tables: ["orders", "customers"],
      suggestions: [
        {
          left_table: "orders",
          left_column: "customer_id",
          right_table: "customers",
          right_column: "customer_id",
          left_type: "BIGINT",
          right_type: "BIGINT",
          eligible: false,
          reason: "右侧键有 1 条重复值",
          total_rows: 3,
          non_null: 3,
          unique: 2,
          null_count: 0,
          duplicate_count: 1,
        },
      ],
    });
    render(
      <ProjectRelationsDialog
        project={project}
        onClose={() => {}}
        onConfirmed={() => {}}
      />,
    );
    expect(await screen.findByText(/右侧键有 1 条重复值/)).toBeInTheDocument();
  });
});
