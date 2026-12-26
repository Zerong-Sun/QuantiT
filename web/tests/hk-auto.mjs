import { chromium } from "playwright-core";
import assert from "node:assert/strict";
const browser = await chromium.launch(
  process.env.CHROME_PATH
    ? { executablePath: process.env.CHROME_PATH }
    : { channel: "chrome" },
);
try {
  const page = await browser.newPage({
    viewport: { width: 1366, height: 850 },
  });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(
    new URL("/desk", process.env.QUANTIT_URL ?? "http://127.0.0.1:8000").href,
  );
  await page
    .getByRole("button", { name: "港股正股与轮证", exact: true })
    .click();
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
  const study = page
    .locator("main.ha details")
    .filter({ hasText: "策略检验 ·" });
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
  const base = process.env.QUANTIT_URL ?? "http://127.0.0.1:8000";
  await page.goto(base);
  await page.locator(".model-pair strong").first().waitFor();
  assert.equal(await page.title(), "运行总览 · QuantiT");
  assert(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  );
  await page.getByRole("link", { name: /看做多候选/ }).click();
  const pressed = (name) =>
    page.getByRole("button", { name, exact: true, pressed: true }).waitFor();
  await pressed("做多");
  assert.equal(await page.title(), "港股正股与轮证 · QuantiT");
  await page.getByText(/不能当胜率/).waitFor();
  await page.goBack();
  await page.getByRole("link", { name: /看认购证/ }).click();
  await pressed("仅认购");
  await page.getByRole("button", { name: "仅认沽" }).click();
  await page.reload();
  await pressed("仅认沽");
  // Exercise both directions and the distinction between screening and a plan.
  const snapshot = await (
    await page.request.get(new URL("/api/v1/hk-auto", base).href)
  ).json();
  const { report: r } = snapshot;
  r.picks = [1, -1].map((side) => ({
    side,
    code: String(side),
    name: side > 0 ? "多头样本" : "空头样本",
    grade: "+0.100",
    close: 10,
    strength: 0.02,
    z: -side,
    action: side > 0 ? "市场过滤" : "拟开仓",
  }));
  r.regime = "只做空";
  const w = r.wheel;
  w.rows = [1, -1].map((side) => ({
    stock: side > 0 ? "00001" : "00002",
    side,
    turn: side,
    move: 0.07,
    ratio: 1.25,
    asof: "15:30",
  }));
  w.final = true;
  w.orders = [
    {
      code: "99999",
      stock: "00002",
      side: -1,
      price: 0.1,
      expiry: "2027-04-30",
      qty: 10000,
    },
  ];
  await page.route("**/api/v1/hk-auto", (route) =>
    route.fulfill({ json: snapshot }),
  );
  await page.goto(new URL("/hk-auto?side=long", base).href);
  const verdict = page.locator(".ha-verdict");
  await verdict.getByText(/暂无新增做多计划/).waitFor();
  assert(!(await verdict.innerText()).includes("空头样本"));
  await page.getByRole("button", { name: "做空", exact: true }).click();
  assert((await verdict.innerText()).includes("空头样本"));
  await page.goto(new URL("/hk-auto?view=wheel&side=call", base).href);
  await verdict.getByText(/未生成该方向/).waitFor();
  assert(!(await verdict.innerText()).includes("99999"));
  await page.getByRole("button", { name: "仅认沽" }).click();
  assert((await verdict.innerText()).includes("99999"));
  assert.equal(await page.locator(".ha-signal tbody tr").count(), 1);
  w.final = false;
  w.orders = [];
  await page.reload();
  await verdict.getByText(/收盘后筛合约/).waitFor();
  // The scheduler still publishes wheel data when the stock scan fails.
  await page.clock.setFixedTime(new Date("2026-12-24T12:22:00+08:00"));
  snapshot.status = { stamp: "2026-12-24 12:22", error: "正股扫描失败" };
  Object.assign(w, { day: "2026-12-24", stamp: "2026-12-24 12:21", final: true });
  await page.reload();
  await verdict.getByText(/收盘确认/).waitFor();
  assert.equal(await page.locator("main.ha [role=alert]").count(), 0);
  await page.getByRole("button", { name: "正股 V2" }).click();
  await page.getByRole("alert").filter({ hasText: "正股扫描失败" }).waitFor();
  // A newly generated report about an earlier session remains historical.
  w.day = "2026-12-23";
  await page.goto(new URL("/hk-auto?view=wheel", base).href);
  await verdict.getByText(/交易日 2026-12-23 · 补录于 2026-12-24/).waitFor();
  await page.getByRole("alert").filter({ hasText: "请核对交易日" }).waitFor();
  await page.goto(base);
  const wheelCard = page.locator(".model-pair article").nth(1);
  await wheelCard.getByText("上次快照").waitFor();
  assert.match(await wheelCard.innerText(), /交易日 2026-12-23/);
  r.wheel = { day: w.day, error: "轮证数据缺失" };
  snapshot.status.error = null;
  await page.goto(new URL("/hk-auto?view=wheel", base).href);
  await page.getByRole("alert").filter({ hasText: "轮证数据缺失" }).waitFor();
  assert.match(await page.locator("main.ha h1").innerText(), /更新异常/);
  r.wheel = { day: w.day };
  await page.goto(base);
  await wheelCard.getByText("轮证快照格式异常").waitFor();
  await page.locator(".model-pair article").first().getByText(/做多候选 1 只/).waitFor();
  delete r.picks;
  await page.reload();
  await page.getByText("暂时无法读取正股扫描").waitFor();
  await page.locator(".strategy-card").first().waitFor();
  assert.deepEqual(errors, []);
  console.log("Passed");
} finally {
  await browser.close();
}
