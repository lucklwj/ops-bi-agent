import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { PendingProjects } from "@/features/workbench/components/pending-projects";
import type { UploadProjectSummary } from "@/lib/api/types";

const projects: UploadProjectSummary[] = [
  {
    project_id: "up_11111111",
    name: "待确认项目",
    status: "ok",
    needs_relations: true,
    error: null,
    created_at: "2026-01-01T00:00:00Z",
  },
  {
    project_id: "up_22222222",
    name: "失败项目",
    status: "error",
    needs_relations: false,
    error: "解析失败",
    created_at: "2026-01-01T00:00:00Z",
  },
];

describe("PendingProjects", () => {
  it("offers resume for ready projects and discard for both ready/error projects", async () => {
    const resume = vi.fn();
    const discard = vi.fn();
    render(
      <PendingProjects
        projects={projects}
        busyId={null}
        onResume={resume}
        onDiscard={discard}
      />,
    );
    expect(screen.getByText("待确认的多表项目")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "继续确认" }));
    expect(resume).toHaveBeenCalledWith("up_11111111");
    const discardButtons = screen.getAllByRole("button", { name: "放弃" });
    expect(discardButtons).toHaveLength(2);
    await userEvent.click(discardButtons[1]);
    expect(discard).toHaveBeenCalledWith(projects[1]);
  });
});
