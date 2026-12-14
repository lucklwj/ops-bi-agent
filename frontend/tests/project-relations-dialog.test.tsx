import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ProjectRelationsDialog } from "@/features/workbench/components/project-relations-dialog";
import type { UploadProject } from "@/lib/api/types";

const { getProjectRelations, confirmProjectRelations, previewProjectRelation } = vi.hoisted(() => ({
  getProjectRelations: vi.fn(async () => ({
    primary_table: "orders",
    tables: ["orders", "customers"],
    columns: {
      orders: [
        { name: "customer_id", label: "customer_id", type: "VARCHAR", family: "string" },
        { name: "buyer_id", label: "buyer_id", type: "VARCHAR", family: "string" },
      ],
      customers: [
        { name: "customer_id", label: "customer_id", type: "VARCHAR", family: "string" },
      ],
    },
    suggestions: [
      {
        left_table: "orders",
        left_column: "customer_id",
        right_table: "customers",
        right_column: "customer_id",
        left_type: "VARCHAR",
        right_type: "VARCHAR",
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
  previewProjectRelation: vi.fn(async () => ({
    left_table: "orders",
    left_column: "buyer_id",
    right_table: "customers",
    right_column: "customer_id",
    left_type: "VARCHAR",
    right_type: "VARCHAR",
    eligible: true,
    reason: "",
    total_rows: 2,
    non_null: 2,
    unique: 2,
    null_count: 0,
    duplicate_count: 0,
  })),
}));

vi.mock("@/lib/api/client", () => ({
  getProjectRelations,
  confirmProjectRelations,
  previewProjectRelation,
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
  getProjectRelations.mockReset();
  confirmProjectRelations.mockClear();
  previewProjectRelation.mockClear();
  getProjectRelations.mockResolvedValue({
    primary_table: "orders",
    tables: ["orders", "customers"],
    columns: {
      orders: [
        { name: "customer_id", label: "customer_id", type: "VARCHAR", family: "string" },
        { name: "buyer_id", label: "buyer_id", type: "VARCHAR", family: "string" },
      ],
      customers: [
        { name: "customer_id", label: "customer_id", type: "VARCHAR", family: "string" },
      ],
    },
    suggestions: [
      {
        left_table: "orders",
        left_column: "customer_id",
        right_table: "customers",
        right_column: "customer_id",
        left_type: "VARCHAR",
        right_type: "VARCHAR",
        eligible: true,
        reason: "",
        total_rows: 2,
        non_null: 2,
        unique: 2,
        null_count: 0,
        duplicate_count: 0,
      },
    ],
  });
});

describe("ProjectRelationsDialog", () => {
  it("preselects an eligible same-name candidate and submits the confirmed view", async () => {
    const confirmed = vi.fn();
    render(
      <ProjectRelationsDialog
        open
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

  it("blocks selecting a third relation once two are active", async () => {
    getProjectRelations.mockResolvedValueOnce({
      primary_table: "orders",
      tables: ["orders", "customers", "products", "dim"],
      columns: {
        orders: [{ name: "customer_id", label: "customer_id", type: "VARCHAR", family: "string" }],
        customers: [{ name: "customer_id", label: "customer_id", type: "VARCHAR", family: "string" }],
      },
      suggestions: ["customers", "products", "dim"].map((right) => ({
        left_table: "orders",
        left_column: "customer_id",
        right_table: right,
        right_column: "customer_id",
        left_type: "VARCHAR",
        right_type: "VARCHAR",
        eligible: true,
        reason: "",
        total_rows: 2,
        non_null: 2,
        unique: 2,
        null_count: 0,
        duplicate_count: 0,
      })),
    });
    render(
      <ProjectRelationsDialog
        open
        project={project}
        onClose={() => {}}
        onConfirmed={() => {}}
      />,
    );
    await waitFor(() => expect(getProjectRelations).toHaveBeenCalled());
    const checkboxes = await screen.findAllByRole("checkbox");
    expect(checkboxes).toHaveLength(3);
    expect(checkboxes[0]).toBeChecked();
    expect(checkboxes[1]).toBeChecked();
    expect(checkboxes[2]).toBeDisabled();
  });

  it("allows different left/right column names and validates via preview", async () => {
    getProjectRelations.mockResolvedValueOnce({
      primary_table: "orders",
      tables: ["orders", "customers"],
      columns: {
        orders: [
          { name: "buyer_id", label: "buyer_id", type: "VARCHAR", family: "string" },
        ],
        customers: [
          { name: "customer_id", label: "customer_id", type: "VARCHAR", family: "string" },
        ],
      },
      suggestions: [],
    });
    const confirmed = vi.fn();
    render(
      <ProjectRelationsDialog
        open
        project={project}
        onClose={() => {}}
        onConfirmed={confirmed}
      />,
    );
    await waitFor(() => expect(getProjectRelations).toHaveBeenCalled());
    await userEvent.click(screen.getByRole("checkbox"));
    await userEvent.selectOptions(screen.getByLabelText("主表左键"), "buyer_id");
    await userEvent.selectOptions(screen.getByLabelText("关联表右键"), "customer_id");
    await waitFor(() => expect(previewProjectRelation).toHaveBeenCalled());
    await waitFor(() => expect(screen.getByText(/右侧 2 行/)).toBeInTheDocument());
    await userEvent.click(screen.getByRole("button", { name: "确认并开始分析" }));
    await waitFor(() => expect(confirmProjectRelations).toHaveBeenCalledOnce());
    expect(confirmProjectRelations).toHaveBeenCalledWith("up_12345678", {
      primary_table: "orders",
      relations: [
        {
          right_table: "customers",
          left_column: "buyer_id",
          right_column: "customer_id",
          join_type: "left",
        },
      ],
    });
    expect(confirmed).toHaveBeenCalledWith("up_12345678");
  });
});
