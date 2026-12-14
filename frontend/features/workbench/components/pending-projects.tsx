"use client";

import { Button } from "@/components/ui/button";
import type { UploadProjectSummary } from "@/lib/api/types";

export function PendingProjects({
  projects,
  busyId,
  onResume,
  onDiscard,
}: {
  projects: UploadProjectSummary[];
  busyId: string | null;
  onResume: (projectId: string) => void;
  onDiscard: (project: UploadProjectSummary) => void;
}) {
  if (!projects.length) return null;
  return (
    <section
      aria-label="待确认的多表项目"
      className="mb-4 rounded-xl border border-[#c7d7fb] bg-primary-soft px-4 py-3"
    >
      <div className="mb-2 flex items-center justify-between gap-2">
        <h2 className="text-[13px] font-semibold">待确认的多表项目</h2>
        <span className="text-[11.5px] text-muted">关闭弹窗后可从这里继续</span>
      </div>
      <ul className="space-y-2">
        {projects.map((project) => (
          <li
            key={project.project_id}
            className="flex flex-wrap items-center gap-2 rounded-lg border border-line bg-surface px-3 py-2"
          >
            <span className="min-w-0 flex-1 truncate text-[12.5px] font-medium">
              {project.name || project.project_id}
            </span>
            <span className="text-[11.5px] text-muted">
              {project.status === "error" ? "解析失败" : "等待确认关联"}
            </span>
            {project.status === "ok" ? (
              <Button
                variant="primary"
                onClick={() => onResume(project.project_id)}
                disabled={busyId === project.project_id}
              >
                继续确认
              </Button>
            ) : null}
            <Button
              onClick={() => onDiscard(project)}
              disabled={busyId === project.project_id}
            >
              放弃
            </Button>
          </li>
        ))}
      </ul>
    </section>
  );
}
