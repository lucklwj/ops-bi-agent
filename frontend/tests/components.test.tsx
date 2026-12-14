import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Dialog } from "@/components/ui/dialog";
import { StageTimeline } from "@/features/workbench/components/stage-timeline";
import { Composer } from "@/features/workbench/components/composer";
import { ChatTurn } from "@/features/workbench/components/chat-turn";
import { InsightBlock } from "@/features/workbench/components/insight-block";
import { buildBrief, buildBriefHtml } from "@/features/workbench/export";
import type { ChartPayload, Insight } from "@/lib/api/types";
import type { UiTurn } from "@/lib/state/turn-machine";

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
    expect(screen.getByLabelText("输入分析问题")).toHaveAttribute(
      "placeholder",
      expect.stringContaining("GMV"),
    );
  });
});

describe("dialog ids", () => {
  it("keeps title ids unique when two dialogs are mounted", () => {
    const { container } = render(
      <>
        <Dialog open={false} onClose={() => {}} title="数据集与推荐问题">
          a
        </Dialog>
        <Dialog open={false} onClose={() => {}} title="SQL 明细" wide>
          b
        </Dialog>
      </>,
    );
    const dialogs = Array.from(container.querySelectorAll("dialog"));
    const ids = dialogs.map((dialog) => dialog.getAttribute("aria-labelledby"));
    expect(new Set(ids).size).toBe(2);
    for (const id of ids) {
      expect(document.getElementById(id as string)).toBeInTheDocument();
    }
  });
});

describe("InsightBlock", () => {
  it("separates facts from labelled hypotheses", () => {
    const insight: Insight = {
      headline: "GMV 上升",
      facts: [{ text: "2011-11 为峰值", step_id: "s1" }],
      hypotheses: [{ text: "可能与年末促销有关", basis: "季节性" }],
      caveats: [],
      next_suggestions: [],
      generated_by: "mock",
    };
    render(<InsightBlock insight={insight} onAsk={() => {}} />);
    expect(screen.getByText("数据事实")).toBeInTheDocument();
    expect(screen.getByText("归因推测")).toBeInTheDocument();
    expect(screen.getByText("待验证")).toBeInTheDocument();
    expect(screen.getByText("2011-11 为峰值")).toBeInTheDocument();
    expect(screen.getByText(/可能与年末促销有关/)).toBeInTheDocument();
  });

  it("falls back to legacy bullets", () => {
    const insight: Insight = {
      headline: "旧数据",
      bullets: [{ text: "历史要点 1" }],
      caveats: [],
      next_suggestions: [],
      generated_by: "mock",
    };
    render(<InsightBlock insight={insight} onAsk={() => {}} />);
    expect(screen.getByText("历史要点 1")).toBeInTheDocument();
    expect(screen.queryByText("归因推测")).toBeNull();
  });

  it("compact mode folds extras and opens step evidence", async () => {
    const onOpenStep = vi.fn();
    const insight: Insight = {
      headline: "紧凑洞察",
      facts: [
        { text: "事实一", step_id: "s1" },
        { text: "事实二", step_id: "s2" },
        { text: "事实三", step_id: "s1" },
        { text: "事实四", step_id: "s2" },
      ],
      hypotheses: [
        { text: "推测一" },
        { text: "推测二" },
        { text: "推测三", basis: "隐藏依据" },
      ],
      caveats: ["说明一", "说明二", "说明三"],
      next_suggestions: ["不该出现的建议"],
      generated_by: "mock",
    };
    render(<InsightBlock insight={insight} compact onOpenStep={onOpenStep} />);
    expect(screen.getByText("紧凑洞察")).toBeInTheDocument();
    expect(screen.getByText("数据事实")).toBeInTheDocument();
    expect(screen.getByText("归因推测")).toBeInTheDocument();
    expect(screen.getByText(/展开全部洞察/)).toBeInTheDocument();
    expect(screen.queryByText(/不该出现的建议/)).toBeNull();
    await userEvent.click(screen.getAllByRole("button", { name: "步骤 2" })[0]);
    expect(onOpenStep).toHaveBeenCalledWith("s2");
    await userEvent.click(screen.getByText(/展开全部洞察/));
    expect(screen.getByText(/隐藏依据/)).toBeInTheDocument();
  });
});

const handlers = {
  onAsk: () => {},
  onOpenSql: () => {},
  onOpenStep: () => {},
  onPin: () => {},
  onFeedback: () => {},
};

describe("ChatTurn", () => {
  it("shows one neutral empty message and no load button", () => {
    const text = "当前条件下没有数据；可以放宽时间范围、去掉过滤条件或换个维度再看。";
    const turn: UiTurn = {
      id: "empty-1",
      question: "条件太窄",
      status: "empty",
      stages: [],
      notice: { level: "warning", text },
    };
    const onLoad = vi.fn();
    render(<ChatTurn turn={turn} onLoad={onLoad} {...handlers} />);
    expect(screen.getAllByText(text)).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "加载历史结果" })).toBeNull();
  });

  it("renders the assumptions of the resolved spec", () => {
    const chart: ChartPayload = {
      turn_id: "t2",
      chart: {
        type: "table",
        x: null,
        y: ["gmv"],
        series: null,
        title: "对比",
        number_format: { gmv: "currency" },
        labels: { gmv: "GMV" },
        unit: null,
        note: null,
      },
      columns: ["period", "gmv"],
      rows: [["current", 1]],
      row_count: 1,
      truncated: false,
      sql: "SELECT 1",
      spec: { assumptions: ["指标口径不一致，已保留与主指标同口径的 gmv"] },
      metric_names: ["GMV"],
    };
    const turn: UiTurn = {
      id: "t2",
      question: "对比",
      status: "succeeded",
      stages: [],
      chart,
    };
    render(<ChatTurn turn={turn} {...handlers} />);
    expect(screen.getByText(/口径说明/)).toHaveTextContent("已保留与主指标同口径");
  });

  it("renders clarification options and delegates the chosen spec", async () => {
    const onClarify = vi.fn();
    const turn: UiTurn = {
      id: "clarify-1",
      question: "最近业务怎么样",
      status: "clarifying",
      stages: [],
      clarification: {
        question: "请选择口径",
        options: [
          {
            label: "GMV 趋势",
            description: "按 GMV",
            spec: { intent: "trend" },
            assumptions: [],
          },
          {
            label: "订单趋势",
            description: "按订单数",
            spec: { intent: "kpi" },
            assumptions: [],
          },
        ],
      },
    };
    render(<ChatTurn turn={turn} {...handlers} onClarify={onClarify} />);
    expect(screen.getByText("请选择口径")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /GMV 趋势/ }));
    expect(onClarify).toHaveBeenCalledOnce();
    expect(onClarify.mock.calls[0][1].spec).toEqual({ intent: "trend" });
  });

  it("explains a running turn and offers a refresh action", async () => {
    const turn: UiTurn = {
      id: "running-1",
      question: "还在跑的分析",
      status: "running",
      stages: [],
    };
    const onLoad = vi.fn();
    render(<ChatTurn turn={turn} onLoad={onLoad} {...handlers} />);
    expect(screen.getByText(/仍在后台执行/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "刷新状态" }));
    expect(onLoad).toHaveBeenCalledOnce();
  });

  it("renders a two-step diagnostic path", () => {
    const table = {
      type: "table" as const,
      x: null,
      y: ["gmv"],
      series: null,
      title: "步骤结果",
      number_format: { gmv: "currency" },
      labels: { gmv: "GMV" },
      unit: null,
      note: null,
    };
    const chart: ChartPayload = {
      turn_id: "diag",
      chart: table,
      columns: ["period", "gmv"],
      rows: [["2011-04", 1]],
      row_count: 1,
      truncated: false,
      sql: "SELECT 1",
      spec: {},
      metric_names: ["GMV"],
      diagnostic: {
        anomaly: { period: "2011-04", start: "2011-04-01", end: "2011-04-30", pct: -0.25 },
        dimension: { field: "country", label: "国家" },
        metric: "gmv",
      },
      steps: [
        {
          step_id: "s1",
          index: 1,
          title: "整体趋势",
          purpose: "先确认整体走势",
          chart: table,
          columns: ["period", "gmv"],
          rows: [["2011-04", 1]],
          row_count: 1,
          sql: "SELECT 1",
          spec: {},
          status: "ok",
        },
        {
          step_id: "s2",
          index: 2,
          title: "2011-04 的国家贡献",
          purpose: "拆解贡献来源",
          chart: table,
          columns: ["country", "gmv"],
          rows: [["英国", 1]],
          row_count: 1,
          sql: "SELECT 2",
          spec: {},
          status: "ok",
        },
      ],
    };
    const turn: UiTurn = {
      id: "diag",
      question: "为什么最近 GMV 下跌",
      status: "succeeded",
      stages: [],
      chart,
    };
    render(<ChatTurn turn={turn} {...handlers} />);
    expect(screen.getByText(/自动下钻/)).toBeInTheDocument();
    expect(screen.getByText("步骤 1")).toBeInTheDocument();
    expect(screen.getByText("步骤 2")).toBeInTheDocument();
    expect(screen.getByText("整体趋势")).toBeInTheDocument();
    expect(screen.getByText("2011-04 的国家贡献")).toBeInTheDocument();
  });

  it("pins a specific diagnostic step", async () => {
    const table = {
      type: "table" as const,
      x: null,
      y: ["gmv"],
      series: null,
      title: "步骤结果",
      number_format: { gmv: "currency" },
      labels: { gmv: "GMV" },
      unit: null,
      note: null,
    };
    const chart: ChartPayload = {
      turn_id: "diag-pin",
      chart: table,
      columns: ["period", "gmv"],
      rows: [["2011-04", 1]],
      row_count: 1,
      truncated: false,
      sql: "SELECT 1",
      spec: {},
      metric_names: ["GMV"],
      steps: [
        {
          step_id: "s1",
          index: 1,
          title: "整体趋势",
          purpose: "先确认整体走势",
          chart: table,
          columns: ["period", "gmv"],
          rows: [["2011-04", 1]],
          row_count: 1,
          sql: "SELECT 1",
          spec: {},
          status: "ok",
        },
        {
          step_id: "s2",
          index: 2,
          title: "2011-04 的国家贡献",
          purpose: "拆解贡献来源",
          chart: table,
          columns: ["country", "gmv"],
          rows: [["英国", 1]],
          row_count: 1,
          sql: "SELECT 2",
          spec: {},
          status: "ok",
        },
      ],
    };
    const turn: UiTurn = {
      id: "diag-pin",
      question: "为什么最近 GMV 下跌",
      status: "succeeded",
      stages: [],
      chart,
    };
    const onPin = vi.fn();
    const view = render(<ChatTurn turn={turn} {...handlers} onPin={onPin} />);
    const buttons = screen.getAllByRole("button", { name: "固定此步骤" });
    await userEvent.click(buttons[1]);
    expect(onPin).toHaveBeenCalledWith(turn, "s2");

    view.rerender(
      <ChatTurn
        turn={{ ...turn, pinned: true, pinnedSteps: ["s1"] }}
        {...handlers}
        onPin={onPin}
      />,
    );
    expect(screen.getByRole("button", { name: "固定到看板" })).toBeEnabled();
  });
});

describe("buildBrief", () => {
  it("includes every diagnostic step table and SQL", () => {
    const table = {
      type: "table" as const,
      x: null,
      y: ["gmv"],
      series: null,
      title: "步骤结果",
      number_format: { gmv: "currency" },
      labels: { gmv: "GMV" },
      unit: null,
      note: null,
    };
    const turn: UiTurn = {
      id: "brief",
      question: "为什么最近 GMV 下跌",
      status: "succeeded",
      stages: [],
      insight: {
        headline: "结论",
        facts: [{ text: "事实", step_id: "s1" }],
        hypotheses: [{ text: "可能", basis: "依据" }],
        caveats: [],
        next_suggestions: [],
        generated_by: "mock",
      },
      chart: {
        turn_id: "brief",
        chart: table,
        columns: ["period", "gmv"],
        rows: [["2011-01", 1]],
        row_count: 1,
        truncated: false,
        sql: "SELECT 1",
        spec: {},
        metric_names: ["GMV"],
        steps: [
          {
            step_id: "s1",
            index: 1,
            title: "整体趋势",
            purpose: "先确认整体走势",
            chart: table,
            columns: ["period", "gmv"],
            rows: [["2011-01", 1]],
            row_count: 1,
            sql: "SELECT 1",
            spec: {},
            status: "ok",
          },
          {
            step_id: "s2",
            index: 2,
            title: "2011-04 的国家贡献",
            purpose: "拆解贡献来源",
            chart: table,
            columns: ["country", "gmv"],
            rows: [["英国", 2]],
            row_count: 1,
            sql: "SELECT 2",
            spec: {},
            status: "ok",
          },
        ],
      },
    };
    const markdown = buildBrief(turn) ?? "";
    expect(markdown).toContain("## 分析步骤");
    expect(markdown).toContain("### 步骤 1：整体趋势");
    expect(markdown).toContain("### 步骤 2：2011-04 的国家贡献");
    expect(markdown).toContain("SELECT 2");
    expect(markdown).not.toContain("## 数据\n");
  });
});

describe("buildBriefHtml", () => {
  it("embeds PNG chart images cleanly without heavy report cover styling", () => {
    const png = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";
    const barChart = {
      type: "bar" as const,
      x: "region",
      y: ["gmv"],
      series: null,
      title: "<script>alert(1)</script> 战区对比",
      number_format: { gmv: "currency" },
      labels: { region: "战区", gmv: "GMV" },
      unit: null,
      note: "口径：已剔除取消单",
    };
    const turn: UiTurn = {
      id: "brief-html",
      question: "各战区 GMV 如何",
      status: "succeeded",
      stages: [],
      insight: {
        headline: "华东最高",
        facts: [{ text: "华东 GMV 100 元", step_id: "s1" }],
        hypotheses: [{ text: "头部城市拉动", basis: "华东占比较高" }],
        caveats: ["仅统计已完成订单"],
        next_suggestions: [],
        generated_by: "mock",
      },
      chart: {
        turn_id: "brief-html",
        chart: barChart,
        columns: ["region", "gmv"],
        rows: [["华东", 100]],
        row_count: 1,
        truncated: false,
        sql: "SELECT region, gmv FROM orders",
        spec: {},
        metric_names: ["GMV"],
        steps: [
          {
            step_id: "s1",
            index: 1,
            title: "步骤一",
            purpose: "查看整体",
            chart: barChart,
            columns: ["region", "gmv"],
            rows: [["华东", 100]],
            row_count: 1,
            sql: "SELECT 1",
            spec: {},
            status: "ok",
          },
          {
            step_id: "s2",
            index: 2,
            title: "步骤二",
            purpose: "下钻对比",
            chart: barChart,
            columns: ["region", "gmv"],
            rows: [["华南", 80]],
            row_count: 1,
            sql: "SELECT 2",
            spec: {},
            status: "ok",
          },
        ],
      },
    };

    const html = buildBriefHtml(turn, { steps: { s1: png, s2: "javascript:alert(1)" } }) ?? "";
    expect(html).toContain(png);
    expect(html).not.toContain("javascript:alert(1)");
    expect(html).not.toContain("<script>alert(1)</script>");
    expect(html).toContain("&lt;script&gt;alert(1)&lt;/script&gt;");
    expect(html).not.toContain("cover-page");
    expect(html).not.toContain("一、");
  });
});
