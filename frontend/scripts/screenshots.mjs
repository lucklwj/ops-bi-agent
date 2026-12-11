import { chromium } from "@playwright/test";

const BASE = "http://127.0.0.1:3000";
const OUT = "../screens";

const browser = await chromium.launch({ channel: "chrome", headless: true });
const errors = [];

async function newPage(width, height) {
  const page = await browser.newPage({ viewport: { width, height } });
  page.on("pageerror", (error) => errors.push(String(error)));
  page.on("console", (message) => {
    if (message.type() === "error") errors.push(message.text());
  });
  return page;
}

async function openAndAsk(page, width) {
  await page.goto(`${BASE}/workbench`, { waitUntil: "networkidle" });
  await page.getByRole("button", { name: /电商交易流水/ }).first().click();
  await page.waitForURL(/session=/, { timeout: 30_000 });
  if (width < 1024) {
    // The rail is a dialog on phones/tablets; ask from the composer instead.
    const composer = page.getByLabel("输入分析问题");
    await composer.fill("近 12 个月 GMV 月度趋势");
    await composer.press("Enter");
  } else {
    await page.getByRole("button", { name: "近 12 个月 GMV 月度趋势" }).click();
  }
  await page.locator('[role="img"]').first().waitFor({ state: "visible", timeout: 120_000 });
  await page.waitForTimeout(800);
}

const desktop = await newPage(1440, 1000);
await desktop.goto(`${BASE}/workbench`, { waitUntil: "networkidle" });
await desktop.screenshot({ path: `${OUT}/01-home.png` });
await openAndAsk(desktop, 1440);
await desktop.screenshot({ path: `${OUT}/03-trend.png` });

await desktop.getByRole("button", { name: "查看 SQL 与数据明细" }).click();
await desktop.getByRole("dialog").waitFor({ state: "visible" });
await desktop.screenshot({ path: `${OUT}/06-sql.png` });
await desktop.getByRole("button", { name: "关闭", exact: true }).click();

await desktop.getByRole("button", { name: "固定到看板" }).click();
await desktop.getByRole("link", { name: "我的看板" }).click();
await desktop.waitForSelector("text=分析看板");
await desktop.waitForTimeout(600);
await desktop.screenshot({ path: `${OUT}/07-board.png` });

await desktop.getByRole("link", { name: "监控" }).click();
await desktop.getByRole("heading", { name: "运行监控" }).waitFor();
await desktop.waitForTimeout(900);
await desktop.screenshot({ path: `${OUT}/08-monitor.png` });

const widths = [
  [1280, 900],
  [768, 1024],
  [390, 844],
];
const overflowReport = [];
for (const [width, height] of widths) {
  const page = await newPage(width, height);
  await page.goto(`${BASE}/workbench`, { waitUntil: "networkidle" });
  const homeOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  await page.screenshot({ path: `${OUT}/rwd-home-${width}.png` });
  await openAndAsk(page, width);
  const workbenchOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  await page.screenshot({ path: `${OUT}/rwd-workbench-${width}.png` });
  overflowReport.push({ width, homeOverflow, workbenchOverflow });
  await page.close();
}

const monitorPage = await newPage(1440, 1000);
await monitorPage.goto(`${BASE}/monitor`, { waitUntil: "networkidle" });
await monitorPage.waitForTimeout(800);
await monitorPage.screenshot({ path: `${OUT}/08-monitor.png` });

await browser.close();
console.log(JSON.stringify({ overflowReport, errors: errors.slice(0, 5) }));
