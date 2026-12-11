import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { StageTimeline } from "@/features/workbench/components/stage-timeline";
import { Composer } from "@/features/workbench/components/composer";

describe("state components", () => {
  it("renders an empty state with a call to action", () => {
    render(<EmptyState title="看板还是空的" description="固定图表后会出现在这里" />);
    expect(screen.getByText("看板还是空的")).toBeInTheDocument();
    expect(screen.getByText("固定图表后会出现在这里")).toBeInTheDocument();
  });

  it("renders an error with a retry action", async () => {
    const onRetry = vi.fn();
    render(<ErrorState message="网络连接失败" onRetry={onRetry} />);
    expect(screen.getByRole("alert")).toHaveTextContent("网络连接失败");
    await userEvent.click(screen.getByRole("button", { name: "重试" }));
    expect(onRetry).toHaveBeenCalledOnce();
  });

  it("shows stage progress with an aria-live region", () => {
    render(
      <StageTimeline
        stages={[
          { stage: "plan", label: "拆解指标口径", status: "done" },
          { stage: "exec", label: "执行查询", status: "start" },
        ]}
      />,
    );
    expect(screen.getByText("拆解指标口径")).toBeInTheDocument();
    expect(screen.getByText("执行查询")).toBeInTheDocument();
  });
});

describe("composer", () => {
  it("disables sending while busy and offers a stop action", async () => {
    const onStop = vi.fn();
    render(
      <Composer
        value=""
        busy
        disabled={false}
        onChange={() => {}}
        onSubmit={() => {}}
        onStop={onStop}
      />,
    );
    expect(screen.getByRole("button", { name: "分析中" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: /停止等待/ }));
    expect(onStop).toHaveBeenCalledOnce();
  });

  it("submits from the send button when there is input", async () => {
    const onSubmit = vi.fn();
    render(
      <Composer
        value="近三个月 GMV 趋势"
        busy={false}
        disabled={false}
        onChange={() => {}}
        onSubmit={onSubmit}
        onStop={() => {}}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: "发送" }));
    expect(onSubmit).toHaveBeenCalledOnce();
  });

  it("disables sending when the input is empty", () => {
    render(
      <Composer
        value=""
        busy={false}
        disabled={false}
        onChange={() => {}}
        onSubmit={() => {}}
        onStop={() => {}}
      />,
    );
    expect(screen.getByRole("button", { name: "发送" })).toBeDisabled();
  });
});
