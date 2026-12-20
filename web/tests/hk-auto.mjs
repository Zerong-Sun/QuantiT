import { chromium } from "playwright-core";
import assert from "node:assert/strict";
const browser = await chromium.launch(process.env.CHROME_PATH
  ? { executablePath: process.env.CHROME_PATH } : { channel: "chrome" });
try {
  const page = await browser.newPage({
    viewport: { width: 1366, height: 850 },
  });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(new URL("/desk", process.env.QUANTIT_URL ?? "http://127.0.0.1:8000").href);
  await page.getByRole("button", { name: "港股多空", exact: true }).click();
  await page.locator(".ha-stats").waitFor({ timeout: 12000 });
  console.log((await page.locator("main.ha").innerText()).slice(0, 405));
  for (const name of ["做多", "做空", "全部"]) {
    await page.getByRole("button", { name, exact: true }).click();
    const sides = await page
      .locator(".ha-list")
      .first()
      .locator("tbody tr td:nth-child(3)")
      .allInnerTexts();
    if (name !== "全部") assert(sides.every((s) => s === name));
  }
  await page.getByText("策略检验 ·", { exact: false }).first().click();
  const study = page.locator("main.ha details").first();
  await study.getByRole("img").waitFor({ timeout: 3000 });
  await study.locator("select").selectOption("0");
  assert((await study.innerText()).includes("1.56%"));
  await study.getByText("验证 · 2024").click();
  assert((await study.innerText()).includes("-4.17%"));
  await page.reload();
  await page.locator(".ha-stats").waitFor({ timeout: 12000 });
  await page.setViewportSize({ width: 390, height: 850 });
  assert(
    await page
      .locator("main.ha")
      .evaluate((e) => e.scrollWidth <= e.clientWidth),
  );
  await page.getByRole("button", { name: "轮证 AA" }).click();
  await page.getByText("小时波动与方向确认").waitFor({ timeout: 4000 });
  assert.equal(
    await page.locator(".ha-list").first().locator("tbody tr").count(),
    24,
  );
  assert(
    await page
      .locator("main.ha")
      .evaluate((e) => e.scrollWidth <= e.clientWidth),
  );
  await page.getByRole("button", { name: "正股 V2" }).click();
  assert.deepEqual(errors, []);
  console.log("Passed");
} finally {
  await browser.close();
}
