import { chromium } from "playwright-core";

const CHROME = "C:/Program Files/Google/Chrome/Application/chrome.exe";
const base = "http://127.0.0.1:8000/";
const errors = [];

const browser = await chromium.launch({ executablePath: CHROME, headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
page.on("console", (message) => {
  if (message.type() === "error") errors.push(message.text());
});
page.on("pageerror", (error) => errors.push(String(error)));

async function waitTurns(count) {
  await page.waitForFunction(
    (expected) => document.querySelectorAll(".answer").length === expected,
    count,
    { timeout: 90000 },
  );
}

await page.goto(base, { waitUntil: "networkidle" });
await page.screenshot({ path: "../screens/01-home.png" });

// Online Retail II (second card)
await page.locator(".dataset-card").nth(1).click();
await page.waitForSelector(".workbench", { timeout: 20000 });
await page.waitForTimeout(400);
await page.screenshot({ path: "../screens/02-workbench.png" });

// 1) trend
await page.locator(".question-chip").nth(0).click();
await waitTurns(1);
await page.waitForSelector(".chart-canvas canvas", { timeout: 60000 });
await page.waitForTimeout(1600);
await page.screenshot({ path: "../screens/03-trend.png" });

// 2) KPI: repurchase share
await page.locator(".question-chip").nth(3).click();
await waitTurns(2);
await page.waitForSelector(".kpi-grid", { timeout: 60000 });
await page.waitForTimeout(900);
await page.screenshot({ path: "../screens/04-kpi.png" });

// 3) multi-turn patch
const composer = page.locator(".composer textarea");
await composer.fill("只看近三个月有复购的用户");
await page.getByRole("button", { name: "发送" }).click();
await waitTurns(3);
await page.waitForTimeout(1500);
await page.screenshot({ path: "../screens/05-multiturn.png" });

// 4) SQL drawer on the first turn
await page.getByRole("button", { name: "查看 SQL 与数据明细" }).first().click();
await page.waitForSelector("pre.sql", { timeout: 15000 });
await page.screenshot({ path: "../screens/06-sql.png" });
const sqlText = await page.locator("pre.sql").first().innerText();
await page.getByRole("button", { name: "关闭" }).click();

// 5) pin trend + KPI, then open the board
await page.getByRole("button", { name: "固定到看板", exact: true }).nth(0).click();
await page.waitForTimeout(500);
await page.getByRole("button", { name: "固定到看板", exact: true }).nth(0).click();
await page.waitForTimeout(500);
await page.getByRole("button", { name: "我的看板" }).click();
await page.waitForSelector(".board-grid", { timeout: 20000 });
await page.waitForTimeout(1400);
await page.screenshot({ path: "../screens/07-board.png" });

// 6) monitor
await page.getByRole("button", { name: "监控", exact: true }).click();
await page.waitForSelector(".metric-card", { timeout: 20000 });
await page.waitForTimeout(1200);
await page.screenshot({ path: "../screens/08-monitor.png" });

// 7) upload a local CSV
await page.getByRole("button", { name: "分析工作台" }).click();
const switchButton = page.getByRole("button", { name: "切换" });
if (await switchButton.count()) {
  await switchButton.click();
}
await page.waitForSelector(".upload-zone", { timeout: 20000 });
await page.setInputFiles(
  'input[type="file"]',
  "D:/dp-workspace/workspace/ops-bi-agent/data/samples/渠道日报_样例.csv",
);
await page.waitForSelector(".workbench", { timeout: 60000 });
await page.waitForTimeout(1500);
await page.screenshot({ path: "../screens/09-upload.png" });

console.log(
  JSON.stringify({
    errors: errors.slice(0, 8),
    trendSqlHasGuard: sqlText.includes("NOT is_cancelled"),
    uploaded: await page.locator(".dataset-summary h3").innerText(),
  }),
);
await browser.close();
