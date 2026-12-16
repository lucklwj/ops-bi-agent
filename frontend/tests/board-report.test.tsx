import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { BoardCard, RefreshPayload } from "@/lib/api/types";

const mockGetBoards = vi.fn<() => Promise<{ cards: BoardCard[]; count: number }>>();
const mockDownloadCardHtml = vi.fn<
  (cardId: string, image?: string | null) => Promise<{ blob: Blob; filename: string }>
>();
const mockCreateReportJob = vi.fn<
  (payload: unknown) => Promise<{
    report_id: string;
    status: "queued" | "running" | "ok";
    progress: string;
    download_url: string | null;
    error: string | null;
    model: string | null;
    tokens_in: number;
    tokens_out: number;
    latency_ms: number;
    created_at: string | null;
  }>
>();
const mockDownloadReportArtifact = vi.fn<
  (url: string) => Promise<{ blob: Blob; filename: string }>
>();
const mockRefreshAllCards = vi.fn<
  (
    cardIds: string[],
  ) => Promise<{ cards: RefreshPayload[]; failures: Array<{ card_id: string; error: string }> }>
>();

vi.mock("@/lib/api/client", () => ({
  getBoards: () => mockGetBoards(),
  getHealth: vi.fn().mockResolvedValue({ upload_mode: "direct" }),
  deleteCard: vi.fn().mockResolvedValue({ status: "ok" }),
  refreshCard: vi.fn(),
  refreshAllCards: (cardIds: string[]) => mockRefreshAllCards(cardIds),
  downloadCardHtml: (cardId: string, image?: string | null) => mockDownloadCardHtml(cardId, image),
  createReportJob: (payload: unknown) => mockCreateReportJob(payload),
  getReportJob: vi.fn(),
  cancelReportJob: vi.fn(),
  presignReportImages: vi.fn(),
  putToPresigned: vi.fn(),
  downloadReportArtifact: (url: string) => mockDownloadReportArtifact(url),
}));

vi.mock("@/components/charts/echart", async () => {
  const React = await import("react");
  const MockEChart = ({ onCaptureReady }: { onCaptureReady?: (capture: (() => string | null) | null) => void }) => {
    const readyRef = React.useRef(onCaptureReady);
    readyRef.current = onCaptureReady;
    React.useEffect(() => {
      readyRef.current?.(() => "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==");
      return () => readyRef.current?.(null);
    }, []);
    return <div data-testid="mock-echart" />;
  };
  return {
    default: MockEChart,
    EChart: MockEChart,
  };
});

import BoardPage from "@/features/board/board-page";

function makeCard(
  cardId: string,
  title: string,
  datasetId = "ds_sales",
  datasetName = "销售看板",
): BoardCard {
  return {
    card_id: cardId,
    title,
    dataset_id: datasetId,
    dataset_name: datasetName,
    spec: { title },
    sql: "SELECT region, gmv FROM sales",
    chart: {
      type: "bar",
      x: "region",
      y: ["gmv"],
      series: null,
      title,
      number_format: { gmv: "currency" },
      labels: { region: "区域", gmv: "成交额" },
      unit: null,
      note: "统计周期：2026-08",
    },
    insight: {
      headline: `${title} 结论`,
      facts: [{ text: "华东成交额 100 元" }],
      hypotheses: [],
      caveats: [],
      next_suggestions: [],
      generated_by: "mock",
    },
    result: {
      columns: ["region", "gmv"],
      rows: [["华东", 100]],
    },
    created_at: new Date().toISOString(),
  };
}

describe("BoardPage multi-select & exports", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.history.replaceState(null, "", "/");
    HTMLDialogElement.prototype.showModal = vi.fn(function (this: HTMLDialogElement) {
      this.open = true;
    });
    HTMLDialogElement.prototype.close = vi.fn(function (this: HTMLDialogElement) {
      this.open = false;
    });
    URL.createObjectURL = vi.fn(() => "blob:mock-url");
    URL.revokeObjectURL = vi.fn();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});

    mockGetBoards.mockResolvedValue({
      cards: [makeCard("card_a", "各战区成交额"), makeCard("card_b", "城市逾期率")],
      count: 2,
    });
    mockDownloadCardHtml.mockResolvedValue({
      blob: new Blob(["<html>brief</html>"], { type: "text/html" }),
      filename: "brief.html",
    });
    mockCreateReportJob.mockResolvedValue({
      report_id: "report_1",
      status: "ok",
      progress: "已完成",
      download_url: "/api/boards/reports/report_1/download",
      error: null,
      model: "mock",
      tokens_in: 0,
      tokens_out: 0,
      latency_ms: 10,
      created_at: new Date().toISOString(),
    });
    mockDownloadReportArtifact.mockResolvedValue({
      blob: new Blob(["<html>report</html>"], { type: "text/html" }),
      filename: "report.html",
    });
    mockRefreshAllCards.mockResolvedValue({ cards: [], failures: [] });
  });

  it("exports single card brief with captured PNG and synthesizes multi-select report in selection order", async () => {
    const user = userEvent.setup();
    render(<BoardPage />);

    await screen.findByText("各战区成交额");

    // Report generation is reached through the weekly configuration flow, not
    // through a separate standalone header button.
    expect(screen.queryByRole("button", { name: /生成综合报告（\d+）/ })).toBeNull();
    expect(screen.getByRole("button", { name: "刷新并配置本周周报" })).toBeEnabled();

    // Export single card brief -> passes captured PNG to downloadCardHtml
    const exportButtons = screen.getAllByRole("button", { name: "导出简报" });
    await user.click(exportButtons[0]);
    await waitFor(() => {
      expect(mockDownloadCardHtml).toHaveBeenCalledWith(
        "card_a",
        expect.stringMatching(/^data:image\/png;base64,/),
      );
    });

    // Select second card first, then first card to verify selection order preservation
    await user.click(screen.getByLabelText("选择看板「城市逾期率」纳入综合报告"));
    await user.click(screen.getByLabelText("选择看板「各战区成交额」纳入综合报告"));

    await user.click(screen.getByRole("button", { name: "刷新并配置本周周报" }));

    const titleInput = screen.getByLabelText("报告主标题");
    await user.clear(titleInput);
    await user.type(titleInput, "8月经营诊断报告");

    await user.click(screen.getByRole("button", { name: "生成综合报告" }));

    await waitFor(() => {
      expect(mockCreateReportJob).toHaveBeenCalledWith(
        expect.objectContaining({
          card_ids: ["card_b", "card_a"],
          title: "8月经营诊断报告",
          subtitle: undefined,
          scenario: "经营复盘、问题诊断、策略评审",
          images: {
            card_b: expect.stringMatching(/^data:image\/png;base64,/),
            card_a: expect.stringMatching(/^data:image\/png;base64,/),
          },
          client_request_id: expect.any(String),
        }),
      );
      expect(mockDownloadReportArtifact).toHaveBeenCalledWith(
        "/api/boards/reports/report_1/download",
      );
    });

    // A completed report can be regenerated with a new title without closing
    // and reopening the dialog.
    await user.clear(titleInput);
    await user.type(titleInput, "9月迭代报告");
    await user.click(screen.getByRole("button", { name: "重新生成综合报告" }));
    await waitFor(() => {
      expect(mockCreateReportJob).toHaveBeenCalledTimes(2);
    });
    expect(mockCreateReportJob).toHaveBeenLastCalledWith(
      expect.objectContaining({ title: "9月迭代报告" }),
    );
  });

  it("filters cards by dataset and exports one report per dataset", async () => {
    const user = userEvent.setup();
    mockGetBoards.mockResolvedValue({
      cards: [
        makeCard("card_a", "各战区成交额", "ds_sales", "销售看板"),
        makeCard("card_b", "城市逾期率", "ds_customer", "客户看板"),
      ],
      count: 2,
    });
    render(<BoardPage />);

    await screen.findByText("各战区成交额");
    expect(screen.getByRole("button", { name: /销售看板/ })).toBeVisible();
    expect(screen.getByRole("button", { name: /客户看板/ })).toBeVisible();

    await user.click(screen.getByRole("button", { name: /销售看板 1/ }));
    expect(screen.queryByText("城市逾期率")).toBeNull();
    await user.click(screen.getByRole("button", { name: /全部 2/ }));
    expect(screen.getByText("城市逾期率")).toBeVisible();

    await user.click(screen.getByLabelText("选择看板「各战区成交额」纳入综合报告"));
    await user.click(screen.getByLabelText("选择看板「城市逾期率」纳入综合报告"));
    await user.click(screen.getByRole("button", { name: "刷新并配置本周周报" }));
    await user.click(screen.getByRole("radio", { name: /按数据集分别导出/ }));
    const generate = screen.getByRole("button", { name: "生成综合报告（按数据集 2 份）" });
    expect(generate).toBeEnabled();
    await user.click(generate);

    await waitFor(() => {
      expect(mockCreateReportJob).toHaveBeenCalledTimes(2);
      expect(mockCreateReportJob).toHaveBeenNthCalledWith(
        1,
        expect.objectContaining({ card_ids: ["card_a"], title: "本周运营周报 · 销售看板" }),
      );
      expect(mockCreateReportJob).toHaveBeenNthCalledWith(
        2,
        expect.objectContaining({ card_ids: ["card_b"], title: "本周运营周报 · 客户看板" }),
      );
      expect(mockDownloadReportArtifact).toHaveBeenCalledTimes(2);
    });
  });

  it("removes a deleted card from the report selection and URL", async () => {
    const user = userEvent.setup();
    render(<BoardPage />);
    await screen.findByText("各战区成交额");

    await user.click(screen.getByLabelText("选择看板「各战区成交额」纳入综合报告"));
    await user.click(screen.getByLabelText("选择看板「城市逾期率」纳入综合报告"));

    const deleteButtons = screen.getAllByRole("button", { name: "删除" });
    await user.click(deleteButtons[0]);
    await user.click(screen.getByRole("button", { name: "确认删除" }));

    await waitFor(() => {
      expect(
        screen.queryByLabelText("选择看板「各战区成交额」纳入综合报告"),
      ).toBeNull();
    });
    await user.click(screen.getByRole("button", { name: "刷新并配置本周周报" }));
    await waitFor(() => {
      expect(mockRefreshAllCards).toHaveBeenCalledWith(["card_b"]);
    });
    expect(window.location.search).not.toContain("card_a");
  });
});
