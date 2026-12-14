import { expect, test } from "@playwright/test";
import path from "node:path";

test("多文件上传、确认关联并进入多表工作台", async ({ page }) => {
  await page.goto("/workbench");
  await page.locator("#csv-upload").setInputFiles([
    path.join(__dirname, "fixtures", "orders.csv"),
    path.join(__dirname, "fixtures", "customers.csv"),
  ]);
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("heading", { name: "确认表关联" })).toBeVisible({ timeout: 60_000 });
  await page.getByRole("button", { name: "取消" }).click();
  await expect(page.getByText("待确认的多表项目")).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "继续确认" }).first().click();
  await expect(dialog.getByRole("heading", { name: "确认表关联" })).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "确认并开始分析" }).click();
  await expect(page).toHaveURL(/session=/, { timeout: 60_000 });
  await expect(page.getByText(/多表项目/).first()).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("customers · name").first()).toBeVisible({ timeout: 60_000 });
});
