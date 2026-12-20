// Read-only smoke test against the local July history and factor snapshots.
import assert from "node:assert/strict";
import { chromium } from "playwright-core";

const browser = await chromium.launch(process.env.CHROME_PATH
  ? { executablePath: process.env.CHROME_PATH } : { channel: "chrome" });
try {
  const page = await browser.newPage({ baseURL: process.env.QUANTIT_URL ?? "http://127.0.0.1:8000" });
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.route("**/api/**", route => {
    if (route.request().method() === "GET") return route.continue();
    errors.push(route.request().method() + " " + route.request().url());
    return route.abort();
  });
  await page.goto("/library");
  const tabs = page.locator(".strategy-tabs button");
  await tabs.first().waitFor();
  assert.ok((await tabs.allTextContents()).every(s => !s.includes("CN Industry ETF Rotation")));
  await page.goto("/history");
  const picker = page.locator(".history-picker");
  await picker.getByText("美股质量", { exact: true }).waitFor();
  assert.equal(await picker.locator("button:visible").count(), 5);
  await picker.locator("summary").click();
  assert.equal(await picker.locator("details button").count(), 6);
  await picker.getByText("行业 ETF", { exact: true }).click();
  await page.locator(".history-result").getByText(/已归档/).waitFor();
  await page.locator(".history-detail h2").filter({hasText: "行业 ETF"}).waitFor();
  await page.locator(".history-detail-grid").waitFor();
  await page.setViewportSize({ width: 390, height: 850 });
  await picker.getByText("20 日动量对照", { exact: true }).click();
  await page.locator(".history-result h2").filter({hasText: "20 日动量"}).waitFor();
  await page.locator(".history-detail-grid").waitFor();
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.goto("/research");
  const card = page.locator('[data-card="strategy-experiments"]');
  await card.getByText("查看已停用策略的独立回测").click();
  assert.equal(await card.locator("tbody tr").count(), 5);
  assert.deepEqual(errors, []);
  console.log("Retirement smoke passed: active list, archived day details, mobile, model history.");
} finally {
  await browser.close();
}
