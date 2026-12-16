import { expect, test } from "@playwright/test";
import path from "node:path";

test("上传数据集可从工作台原地更新并保留看板入口", async ({ page }) => {
  await page.goto("/workbench");
  await page.locator("#csv-upload").setInputFiles(path.join(__dirname, "fixtures", "orders.csv"));
  await expect(page).toHaveURL(/session=/, { timeout: 60_000 });
  await expect(page.getByRole("button", { name: "更新数据" })).toBeVisible({ timeout: 60_000 });

  await page.getByRole("button", { name: "更新数据" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("heading", { name: "更新数据集" })).toBeVisible({ timeout: 30_000 });
  await dialog.locator("#update-files").setInputFiles(path.join(__dirname, "fixtures", "orders_update.csv"));
  await dialog.getByRole("button", { name: "开始更新" }).click();
  await expect(dialog).toBeHidden({ timeout: 60_000 });
  await expect(page.getByText(/数据已就绪：2 行/)).toBeVisible({ timeout: 30_000 });

  await page.reload();
  await expect(page.getByText("orders.csv").first()).toBeVisible({ timeout: 30_000 });

  await page.goto("/workbench");
  await page.getByRole("button", { name: /管理上传数据/ }).click();
  const manageDialog = page.getByRole("dialog");
  await expect(manageDialog.getByRole("heading", { name: "管理上传数据" })).toBeVisible({
    timeout: 30_000,
  });
  await expect(manageDialog.getByRole("button", { name: /更新数据/ }).first()).toBeVisible();

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/workbench");
  await page.getByRole("button", { name: /管理上传数据/ }).click();
  const mobileManage = page.getByRole("dialog");
  await mobileManage.getByRole("button", { name: /orders\.csv/ }).first().click();
  await expect(page).toHaveURL(/session=/, { timeout: 60_000 });
  await page.getByRole("button", { name: "打开数据集信息与推荐问题" }).click();
  const mobileDialog = page.getByRole("dialog");
  await expect(mobileDialog.getByRole("button", { name: "更新数据" })).toBeVisible();
  await mobileDialog.getByRole("button", { name: "更新数据" }).click();
  await expect(page.getByRole("heading", { name: "更新数据集" })).toBeVisible({ timeout: 30_000 });
});
