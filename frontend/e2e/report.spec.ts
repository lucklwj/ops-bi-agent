import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";

test("workbench brief HTML and board multi-select comprehensive report downloads include chart images", async ({
  page,
  request,
}) => {
  const beforeRes = await request.get("/api/boards");
  expect(beforeRes.ok()).toBeTruthy();
  const beforeData = (await beforeRes.json()) as { cards: Array<{ card_id: string }> };
  const existingIds = new Set(beforeData.cards.map((card) => card.card_id));

  const createdIds: string[] = [];

  try {
    await page.goto("/workbench");

    // Pick dataset first when landing on the dataset selector screen
    await page.getByRole("button", { name: /电商交易流水/ }).click();

    const firstQuestion = page.getByRole("button", {
      name: "近 12 个月 GMV 月度趋势",
      exact: true,
    });
    const secondQuestion = page.getByRole("button", {
      name: "销售额 Top 10 的商品",
      exact: true,
    });
    await expect(firstQuestion).toBeVisible();

    // Ask question 1 (trend line chart) and wait for insight + chart actions
    await firstQuestion.click();
    const pinButtons = page.getByRole("button", { name: "固定到看板" });
    await expect(pinButtons.first()).toBeEnabled({ timeout: 30_000 });
    await expect(page.locator("canvas").first()).toBeVisible({ timeout: 20_000 });

    // Workbench brief export -> lightweight HTML with embedded PNG, NO formal cover page
    const briefButtons = page.getByRole("button", { name: "导出简报" });
    const [briefDownload] = await Promise.all([
      page.waitForEvent("download"),
      briefButtons.first().click(),
    ]);
    expect(briefDownload.suggestedFilename()).toMatch(/^bi-brief-.*\.html$/);
    const briefPath = await briefDownload.path();
    expect(briefPath).toBeTruthy();
    const briefHtml = await readFile(briefPath!, "utf8");
    expect(briefHtml).toContain("data:image/png;base64,");
    expect(briefHtml).not.toContain('class="cover-page"');

    // Pin turn 1
    await pinButtons.first().click();
    await expect(page.getByRole("status").filter({ hasText: /已固定|已存在/ })).toBeVisible();

    // Ask question 2 and pin turn 2 (turn 1 button now reads "已固定", so turn 2 is the remaining "固定到看板" button)
    await expect(secondQuestion).toBeEnabled({ timeout: 20_000 });
    await secondQuestion.click();
    await expect(pinButtons.first()).toBeEnabled({ timeout: 30_000 });
    await pinButtons.first().click();
    await expect(page.getByRole("status").filter({ hasText: /已固定|已存在/ })).toBeVisible();

    // Record created cards for cleanup
    const afterPinRes = await request.get("/api/boards");
    const afterPinData = (await afterPinRes.json()) as { cards: Array<{ card_id: string }> };
    for (const card of afterPinData.cards) {
      if (!existingIds.has(card.card_id)) {
        createdIds.push(card.card_id);
      }
    }
    expect(createdIds.length).toBeGreaterThanOrEqual(2);

    // Go to Board
    await page.goto("/board");
    await expect(page.locator("canvas").first()).toBeVisible({ timeout: 20_000 });

    // Single-card brief download on Board -> lightweight HTML
    const boardExportBtns = page.getByRole("button", { name: "导出简报" });
    const [cardBriefDownload] = await Promise.all([
      page.waitForEvent("download"),
      boardExportBtns.first().click(),
    ]);
    expect(cardBriefDownload.suggestedFilename()).toMatch(/\.html$/);
    const cardBriefPath = await cardBriefDownload.path();
    expect(cardBriefPath).toBeTruthy();
    const cardBriefHtml = await readFile(cardBriefPath!, "utf8");
    expect(cardBriefHtml).toContain("data:image/png;base64,");
    expect(cardBriefHtml).not.toContain('class="cover-page"');

    // Multi-select first two board cards and generate comprehensive report
    const checkboxes = page.locator(
      'input[type="checkbox"][aria-label^="选择看板「"]',
    );
    await checkboxes.nth(0).check();
    await checkboxes.nth(1).check();

    const weeklyBtn = page.getByRole("button", { name: "刷新并配置本周周报" });
    await expect(weeklyBtn).toBeEnabled();
    await weeklyBtn.click();

    await page.getByLabel("报告主标题").fill("端到端综合经营分析报告");
    const generateReport = page.getByRole("button", { name: "生成综合报告" });
    await expect(generateReport).toBeInViewport();

    const [reportDownload] = await Promise.all([
      page.waitForEvent("download"),
      generateReport.click(),
    ]);
    expect(reportDownload.suggestedFilename()).toMatch(/\.html$/);
    const reportPath = await reportDownload.path();
    expect(reportPath).toBeTruthy();
    const reportHtml = await readFile(reportPath!, "utf8");
    expect(reportHtml).toContain("端到端综合经营分析报告");
    expect(reportHtml).toContain('class="cover-page"');
    expect(reportHtml).toContain("一、");
    expect(reportHtml).toContain("二、");
    expect(reportHtml).toContain("图 1");
    expect(reportHtml).toContain("data:image/png;base64,");
  } finally {
    for (const cardId of createdIds) {
      await request.delete(`/api/boards/${encodeURIComponent(cardId)}`);
    }
  }
});
