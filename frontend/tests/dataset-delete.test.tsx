import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DatasetRow } from "@/features/workbench/components/dataset-row";
import { UploadedDatasetsDialog } from "@/features/workbench/components/uploaded-datasets-dialog";
import type { Dataset } from "@/lib/api/types";

function dataset(overrides: Partial<Dataset> = {}): Dataset {
  return {
    id: "up_1234abcd",
    name: "wrong.csv",
    subtitle: "上传数据集",
    table: "upload",
    views: [],
    rows: 100,
    anchor: null,
    capabilities: { upload: true },
    time_field: "",
    time_label: "",
    grain: "",
    unit: "",
    source: "",
    license: "",
    ready: true,
    missing_reason: null,
    traps: [],
    columns: [],
    questions: [],
    metrics: [],
    ...overrides,
  };
}

beforeEach(() => {
  HTMLDialogElement.prototype.showModal = vi.fn(function (this: HTMLDialogElement) {
    this.open = true;
  });
  HTMLDialogElement.prototype.close = vi.fn(function (this: HTMLDialogElement) {
    this.open = false;
  });
});

describe("dataset delete action", () => {
  it("renders a delete button for uploaded datasets only and calls onDelete", async () => {
    const onDelete = vi.fn();
    const item = dataset();
    render(<DatasetRow dataset={item} busy={false} onSelect={() => {}} onDelete={onDelete} />);
    await userEvent.click(screen.getByRole("button", { name: "删除数据集：wrong.csv" }));
    expect(onDelete).toHaveBeenCalledWith(item);
  });

  it("hides the delete button for built-in datasets", () => {
    render(
      <DatasetRow
        dataset={dataset({ id: "online_retail_ii", name: "内置数据" })}
        busy={false}
        onSelect={() => {}}
        onDelete={() => {}}
      />,
    );
    expect(screen.queryByRole("button", { name: /删除数据集/ })).not.toBeInTheDocument();
  });

  it("closes the manage dialog before asking for delete confirmation", async () => {
    const onClose = vi.fn();
    const onDelete = vi.fn();
    const item = dataset();
    render(
      <UploadedDatasetsDialog
        open
        onClose={onClose}
        uploads={[item]}
        total={1}
        hasMore={false}
        loading={false}
        busy={false}
        onSelect={() => {}}
        onUpdate={() => {}}
        onDelete={onDelete}
        onLoadMore={() => {}}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: "删除数据集：wrong.csv" }));
    expect(onDelete).toHaveBeenCalledWith(item);
    expect(onClose).toHaveBeenCalled();
  });
});
