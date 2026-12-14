import { expect, test } from "@playwright/test";

test.describe.configure({ mode: "serial" });

function collectConsoleErrors(page: import("@playwright/test").Page): string[] {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(String(error)));
  page.on("console", (message) => {
    if (message.type() === "error") errors.push(message.text());
  });
  return errors;
}

async function openDataset(page: import("@playwright/test").Page) {
  await page.goto("/workbench");
  await page.getByRole("button", { name: /电商交易流水/ }).first().click();
  await expect(page).toHaveURL(/session=/, { timeout: 30_000 });
}

async function askTrend(page: import("@playwright/test").Page) {
  await page.getByRole("button", { name: "近 12 个月 GMV 月度趋势" }).click();
  await expect(page.locator('[role="img"]').first()).toBeVisible({ timeout: 120_000 });
  await expect(page.getByText("产出洞察")).toBeVisible({ timeout: 30_000 });
}

test("核心闭环：选数据集 → 提问 → 图表 → SQL → 固定 → 看板", async ({ page }) => {
  const errors = collectConsoleErrors(page);
  await openDataset(page);
  await askTrend(page);

  await page.getByRole("button", { name: "查看 SQL 与数据明细" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await expect(dialog.getByText(/NOT is_cancelled/)).toBeVisible();
  await expect(dialog.getByRole("table")).toBeVisible();
  await page.getByRole("button", { name: "关闭", exact: true }).click();
  await expect(dialog).toBeHidden();

  await page.getByRole("button", { name: "固定到看板" }).click();
  await page.getByRole("link", { name: "我的看板" }).click();
  await expect(page.getByRole("heading", { name: "分析看板" })).toBeVisible();
  await expect(page.getByText("近 12 个月 GMV 月度趋势").first()).toBeVisible();
  await expect(page.getByText("数据事实").first()).toBeVisible();

  expect(errors).toEqual([]);
});

test("刷新后会话与结果仍在", async ({ page }) => {
  const errors = collectConsoleErrors(page);
  await openDataset(page);
  await askTrend(page);
  const url = page.url();
  expect(url).toContain("session=");

  await page.reload();
  await expect(page.getByText("近 12 个月 GMV 月度趋势").first()).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("button", { name: "查看 SQL 与数据明细" }).first()).toBeVisible({
    timeout: 30_000,
  });
  expect(errors).toEqual([]);
});

test("移动端核心流程可用且无横向滚动", async ({ page }) => {
  const errors = collectConsoleErrors(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/workbench");
  await expect(page.getByRole("navigation", { name: "移动端主导航" })).toBeVisible();

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);

  await page.getByRole("button", { name: /电商交易流水/ }).first().click();
  await expect(page).toHaveURL(/session=/, { timeout: 30_000 });

  // The desktop rail becomes a dialog on phones.
  await page.getByRole("button", { name: "打开数据集信息与推荐问题" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("heading", { name: "推荐问题", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "关闭", exact: true }).click();

  // Free-text ask from the composer, including Enter-to-send.
  const composer = page.getByLabel("输入分析问题");
  await composer.fill("近 12 个月 GMV 月度趋势");
  await composer.press("Enter");
  await expect(page.locator('[role="img"]').first()).toBeVisible({ timeout: 120_000 });

  const afterOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(afterOverflow).toBeLessThanOrEqual(0);
  expect(errors).toEqual([]);
});

test("两步诊断展示分析路径", async ({ page }) => {
  const errors = collectConsoleErrors(page);
  await openDataset(page);
  const composer = page.getByLabel("输入分析问题");
  await composer.fill("为什么最近GMV下跌");
  await composer.press("Enter");
  await expect(page.getByText(/自动下钻/)).toBeVisible({ timeout: 180_000 });
  await expect(page.getByText("步骤 1").first()).toBeVisible();
  await expect(page.getByText("步骤 2").first()).toBeVisible();
  await expect(page.getByRole("heading", { name: "整体趋势" })).toBeVisible();

  await page.getByRole("button", { name: "步骤 2" }).first().click();
  await expect(page.getByRole("tab", { name: /步骤 2/ })).toHaveAttribute("aria-selected", "true");
  await expect(page.locator("pre")).toContainText("country");
  await page.getByRole("button", { name: "关闭", exact: true }).click();

  await page.getByRole("button", { name: "固定此步骤" }).nth(1).click();
  await expect(page.getByText("已固定到分析看板")).toBeVisible();
  expect(errors).toEqual([]);
});

test("首购 cohort 留存表可核对", async ({ page }) => {
  const errors = collectConsoleErrors(page);
  await openDataset(page);
  const composer = page.getByLabel("输入分析问题");
  await composer.fill("新客户首购后，后续月份还有多少人回来购买？");
  await composer.press("Enter");
  await expect(page.getByRole("columnheader", { name: "首购月份" })).toBeVisible();
  await expect(page.getByRole("columnheader", { name: "首购 cohort 规模" })).toBeVisible();
  await expect(
    page.getByRole("columnheader", { name: "首购后第 1 个月回访客户数" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "查看 SQL 与数据明细" }).click();
  await expect(page.locator("pre")).toContainText("cohort_retention");
  await page.getByRole("button", { name: "关闭", exact: true }).click();
  expect(errors).toEqual([]);
});

test("监控页展示耗时与自愈率", async ({ page }) => {
  const errors = collectConsoleErrors(page);
  await page.goto("/monitor");
  await expect(page.getByRole("heading", { name: "运行监控" })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("SQL 首次通过率")).toBeVisible();
  await expect(page.getByText("自愈率", { exact: true })).toBeVisible();
  expect(errors).toEqual([]);
});
