import { chromium } from "playwright-core";

const CHROME = "C:/Program Files/Google/Chrome/Application/chrome.exe";
const BASE = "http://127.0.0.1:8000/";
const WIDTHS = [
  [390, 844],
  [768, 1024],
  [1440, 900],
];

const browser = await chromium.launch({ executablePath: CHROME, headless: true });
const results = [];

for (const [width, height] of WIDTHS) {
  const page = await browser.newPage({ viewport: { width, height } });
  const errors = [];
  page.on("pageerror", (error) => errors.push(String(error)));
  await page.goto(BASE, { waitUntil: "networkidle" });
  const homeOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  await page.screenshot({ path: `../screens/rwd-home-${width}.png` });

  await page.locator(".dataset-card").nth(1).click();
  await page.waitForSelector(".workbench", { timeout: 20000 });
  await page.waitForTimeout(400);
  const workbenchOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  await page.screenshot({ path: `../screens/rwd-workbench-${width}.png` });

  results.push({ width, homeOverflow, workbenchOverflow, errors });
  await page.close();
}

await browser.close();
console.log(JSON.stringify(results));
