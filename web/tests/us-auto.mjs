import { chromium } from "playwright-core";
import assert from "node:assert/strict";
const browser = await chromium.launch(process.env.CHROME_PATH
  ? { executablePath: process.env.CHROME_PATH } : { channel: "chrome" });
try {
  const p = await browser.newPage();
  const errors = [];
  p.on("pageerror", (e) => errors.push(e.message));
  await p.goto(new URL("/desk", process.env.QUANTIT_URL ?? "http://127.0.0.1:8000").href);
  const button = (name) => p.getByRole("button", { name, exact: true });
  await button("美股多空").click({ timeout: 8000 });
  await p.locator(".ha-stats").waitFor({ timeout: 8000 });
  console.log((await p.locator("main.ha").innerText()).slice(0, 450));
  for (const name of ["做多", "做空", "全部"]) {
    await button(name).click();
    const sides = await p
      .locator(".ha-list")
      .first()
      .locator("tbody tr td:nth-child(2)")
      .allInnerTexts();
    if (name !== "全部") assert(sides.every((s) => s === name));
  }
  await p.getByText("历史回测 · 多空", { exact: false }).click();
  await button("验证期 2023–24").click();
  assert((await p.locator("main.ha").innerText()).includes("2.88%"));
  const scan = p.getByRole("region", { name: "美股价值扫描" });
  await scan.getByRole("button", { name: /中盘价值/ }).click();
  assert((await scan.locator("tbody tr").count()) > 0);
  await scan.getByLabel("搜索价值股").fill("BRK.B");
  assert((await scan.locator("tbody").innerText()).includes("BERKSHIRE"));
  await scan.getByRole("button", { name: /标普 500/ }).click();
  await p.reload();
  await p.locator(".ha-stats").waitFor({ timeout: 8000 });
  await p.setViewportSize({ width: 390, height: 850 });
  assert(
    await p.locator("main.ha").evaluate((e) => e.scrollWidth <= e.clientWidth),
  );
  assert.deepEqual(errors, []);
  console.log("Passed");
} finally {
  await browser.close();
}
