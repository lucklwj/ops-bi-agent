import { expect, test } from "@playwright/test";

const QUESTION = "近 12 个月 GMV 月度趋势";

async function startFromHome(page: import("@playwright/test").Page) {
  await page.goto("/workbench");
  await page.getByLabel("选择分析数据集").selectOption({ label: "电商交易流水" });
  await page.getByLabel("问一个关于数据的问题").fill(QUESTION);
  await page.getByRole("button", { name: "开始分析" }).click();
  await expect(page).toHaveURL(/session=/, { timeout: 30_000 });
  const turn = page.getByRole("article").filter({ hasText: QUESTION });
  await expect(turn).toHaveCount(1, { timeout: 30_000 });
  return turn;
}

test("首页提问会自动发送一次并保留在最近对话中", async ({ page }) => {
  const turn = await startFromHome(page);
  await expect(page.locator('[role="img"]').first()).toBeVisible({ timeout: 120_000 });

  await page.reload();
  await expect(turn).toHaveCount(1, { timeout: 30_000 });
});

test("左侧工作区可以置顶并删除当前对话", async ({ page }) => {
  await startFromHome(page);
  await expect(page.locator('[role="img"]').first()).toBeVisible({ timeout: 120_000 });

  const sidebar = page.getByRole("complementary", { name: "最近对话" });
  const activeRow = sidebar
    .locator("li")
    .filter({ has: page.locator('a[aria-current="page"]') });
  await expect(activeRow).toHaveCount(1, { timeout: 30_000 });
  await activeRow.getByRole("button", { name: /更多操作/ }).click();
  await page.getByRole("menuitem", { name: "置顶" }).click();
  const pinned = sidebar.getByRole("region", { name: "置顶的对话" });
  await expect(pinned).toBeVisible({ timeout: 30_000 });

  await page.reload();
  await expect(
    sidebar.getByRole("region", { name: "置顶的对话" }).locator('a[aria-current="page"]'),
  ).toHaveCount(1, { timeout: 30_000 });

  const pinnedRow = sidebar
    .getByRole("region", { name: "置顶的对话" })
    .locator("li")
    .filter({ has: page.locator('a[aria-current="page"]') });
  await pinnedRow.getByRole("button", { name: /更多操作/ }).click();
  await page.getByRole("menuitem", { name: "删除" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("heading", { name: "删除这个对话？" })).toBeVisible();
  await dialog.getByRole("button", { name: "删除", exact: true }).click();
  await expect(page).toHaveURL(/\/workbench$/, { timeout: 30_000 });
});

test("移动端可以从最近对话抽屉查看历史", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await startFromHome(page);

  await page.getByRole("button", { name: "打开最近对话" }).click();
  const drawer = page.getByRole("dialog");
  await expect(drawer).toBeVisible();
  await expect(drawer.getByRole("heading", { name: "最近对话" })).toBeVisible();
  await expect(drawer.getByRole("link", { name: new RegExp(QUESTION) }).first()).toBeVisible();

  await drawer.getByRole("button", { name: "关闭最近对话" }).click();
  await expect(drawer).toBeHidden();
});
