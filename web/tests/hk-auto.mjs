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
  const rules = page.getByRole("group", { name: "认购退出规则" });
  const ruleText = await rules.innerText();
  for (const text of ["2026-12-28", "T+1 至 T+10", "探索性阈值", "止损 15%", "25%", "回撤止盈 10%"])
    assert(ruleText.includes(text), text);
  assert.match(ruleText, /原 24 股 AA 回放.*平仓 10 笔.*平均持有 5.3 个交易日.*净亏 4,604 港元.*仅供探索/);
  await page.getByText(/固定持有 10 日的结果，未检验新认购/).waitFor();
  const history = page.locator("section").filter({ hasText: "固定持有期历史对照" });
  assert.deepEqual(await history.locator("tbody tr td:nth-child(5)").allTextContents(),
    ["13 / 1", "11 / 1", "9 / 1"]);
  assert.match(await history.innerText(), /每档的单笔指标来自 33 个可重叠信号/);
  assert.match(await history.innerText(), /未预扣期末未平仓退出费/);
  await page.getByRole("button", { name: "仅认沽" }).click();
  await page.reload();
  await pressed("仅认沽");
  assert.equal(await rules.count(), 0);
  await page.getByText(/认沽和旧认购仍固定持有 3 个交易日/).waitFor();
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
  assert.match(await verdict.innerText(), /99999.*固定持有 3 日/);
  assert.equal(await page.locator(".ha-signal tbody tr").count(), 1);

  // Apply the policy saved on each instrument, never the date of the latest report.
  const original = { ...w };
  const put = w.orders[0];
  const legacy = { ...put, code: "11111", stock: "00001", side: 1 };
  const call = { ...legacy, code: "22222", exit_policy: "call_flex10", deadline: "2027-01-13" };
  Object.assign(w, { day: "2026-12-28", stamp: "2026-12-29 09:15", call_missed: true, orders: [], holds: [], trades: [] });
  await page.goto(new URL("/hk-auto?view=wheel&side=call", base).href);
  const missed = verdict.getByText("已错过认购登记窗口，未追开。");
  await missed.waitFor();
  assert(!(await verdict.innerText()).includes("未生成该方向"));
  await page.getByRole("button", { name: "全部正股", exact: true }).click();
  await missed.waitFor();
  assert(!(await verdict.innerText()).includes("未生成该方向"));
  await page.getByRole("button", { name: "仅认沽" }).click();
  assert.equal(await missed.count(), 0);
  await verdict.getByText(/未生成该方向/).waitFor();
  await page.goto(base);
  await page.locator(".model-pair").getByText(/已错过认购登记窗口，未追开/).waitFor();
  delete w.call_missed;
  Object.assign(w, { stamp: "2026-12-28 16:21", orders: [call] });
  await page.goto(new URL("/hk-auto?view=wheel&side=call", base).href);
  await verdict.getByText(/22222.*10 日灵活退出.*2027-01-13/).waitFor();
  const portfolio = page.getByRole("region", { name: "轮证持仓与平仓" });
  const position = { entry: "2026-12-29", age: 4, buy: 0.1, mark: 0.11 };
  const flex = { ...call, ...position, peak: 0.12 };
  Object.assign(w, { day: "2027-01-04", stamp: "2027-01-04 16:20", orders: [],
    holds: [flex, { ...put, ...position, entry: "2026-12-30", age: 3 }], trades: [] });
  await page.reload();
  const active = portfolio.locator("p").filter({ hasText: "22222" });
  await active.waitFor();
  assert.match(await active.innerText(), /收盘未触发退出/);
  assert.match(await active.innerText(), /峰值.*0.12.*2027-01-13/);
  assert(!(await active.innerText()).includes("待平仓"));
  assert(!(await active.innerText()).includes("含漏日回放"));
  assert.match(await portfolio.innerText(), /99999 · 待平仓/);
  // A quote at the stop level during the session is not a frozen signal.
  w.final = false;
  flex.mark = 0.085;
  await page.reload();
  await active.getByText(/等待收盘判断/).waitFor();
  assert(!(await active.innerText()).includes("触发止损"));
  w.final = true;
  Object.assign(flex, { exit_reason: "stop", exit_signal: w.day });
  await page.reload();
  await active.getByText(/待下一开盘卖出/).waitFor();
  assert.match(await active.innerText(), /2027-01-04 触发止损/);
  Object.assign(w, { day: "2027-01-05", stamp: "2027-01-05 12:00", final: false });
  Object.assign(flex, { age: 5, stale: true });
  await page.reload();
  await active.getByText(/退出指令已锁定，今日成交待确认/).waitFor();
  assert.doesNotMatch(await active.innerText(), /顺延/);
  Object.assign(w, { stamp: "2027-01-05 16:20", final: true });
  Object.assign(flex, { exit_delay: 1, reconstructed: true });
  await page.reload();
  await active.getByText(/退出顺延/).waitFor();
  assert.match(await active.innerText(), /沿用旧价/);
  assert.match(await active.innerText(), /已顺延 1 个交易日/);
  assert.match(await active.innerText(), /含漏日回放/);
  Object.assign(w, { day: "2027-01-06", stamp: "2027-01-06 12:00", final: false });
  await page.reload();
  await active.getByText(/今日成交待确认/).waitFor();
  assert.match(await active.innerText(), /已顺延 1 个交易日/);
  Object.assign(w, {
    day: "2027-01-13", stamp: "2027-01-13 12:00", holds: [],
    trades: [
      { ...legacy, ...position, entry: "2026-12-18", age: 3, exit: "2026-12-23", sell: 0.11, pnl: 68 },
      { ...flex, exit: "2027-01-06", sell: 0.08, pnl: -227 },
      { ...call, ...position, code: "33333", peak: 0.14, exit_reason: "trail",
        exit_signal: "2027-01-04", exit: "2027-01-05", sell: 0.12, pnl: 167 },
      { ...call, ...position, code: "44444", age: 10, peak: 0.12, exit_reason: "limit",
        exit_signal: "2027-01-12", exit: "2027-01-13", sell: 0.1, pnl: -30 },
    ],
  });
  const trade = (code) => portfolio.locator("details p").filter({ hasText: code }).innerText();
  await page.reload();
  await portfolio.getByText(/平仓记录 · 4 笔（含盘中预演）/).click();
  assert.match(await trade("44444"), /盘中预演/);
  assert.doesNotMatch(await trade("22222"), /盘中预演/);
  Object.assign(w, { stamp: "2027-01-13 16:20", final: true });
  await page.reload();
  await portfolio.getByText("平仓记录 · 4 笔", { exact: true }).click();
  assert.doesNotMatch(await trade("44444"), /盘中预演/);
  assert.match(await trade("11111"), /固定持有 3 日/);
  assert.match(await trade("22222"), /2027-01-06 卖出 0.08.*触发止损.*已顺延 1 个交易日.*含漏日回放/);
  assert.match(await trade("33333"), /2027-01-04 触发回撤止盈/);
  assert.match(await trade("44444"), /2027-01-12 达到时间上限/);
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  Object.assign(w, original);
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
  // A missing quote or malformed policy must not blank the whole workbench
  // or silently turn into a zero-signal, zero-equity or fixed-three-day claim.
  for (const malformed of [
    { rows: [] }, { rows: [{ ...w.rows[0], ratio: null }] }, { equity: null },
    { orders: [{ ...call, price: "bad" }] }, { holds: [{ ...flex, exit_policy: "unknown" }] },
    { trades: [{ ...flex, exit: "2027-01-06", sell: 0.08, pnl: null }] },
    { error: { message: "bad" } },
  ]) {
    r.wheel = { ...w, ...malformed };
    await page.reload();
    await page.getByRole("alert").filter({ hasText: "轮证快照格式异常" }).waitFor();
    assert.equal(await page.locator(".ha-stats").count(), 0);
  }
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
