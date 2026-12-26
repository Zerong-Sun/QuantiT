import { chromium } from "playwright-core";
import assert from "node:assert/strict";

const baseURL = process.env.QUANTIT_URL ?? "http://127.0.0.1:8000";
const browser = await chromium.launch(process.env.CHROME_PATH
  ? { executablePath: process.env.CHROME_PATH }
  : { channel: "chrome" });
const path = "/hk-auto?view=forward";
const track = (id, name) => ({
  id, name, horizon: id === "put" ? 5 : 20, pending: 0, settled: 0, skipped: 0,
  benchmarkCount: 0, zeroRecovery: 0,
  error: null, lastSignal: null, signalDays: 0, meanNet: null, benchmark: null, recent: [],
});
const sample = {
  day: "2027-01-06", entry: "2027-01-07", due: "2027-01-14", exit: null,
  symbols: ["0700.HK"], contract: null, net: null, benchmark: null, status: "pending",
};
const published = {
  registeredAt: "2026-12-26T15:50:00+08:00", firstSession: "2026-12-28",
  checkedAt: "2026-12-26T16:51:00+08:00", nextSession: "2026-12-28",
  reportAvailable: true, error: null,
  tracks: [
    track("ic", "IC 多因子选股"), track("rule", "基本面与低风险组合"),
    track("put", "弱势股认沽"),
  ],
};

try {
  const page = await browser.newPage({ baseURL });
  const errors = [];
  let paperReads = 0;
  let body = published;
  page.on("pageerror", e => errors.push(e.message));
  page.on("request", req => {
    if (req.method() !== "GET") errors.push(req.method() + " " + req.url());
  });
  await page.route("**/api/v1/hk-auto", route => {
    paperReads++;
    return route.fulfill({ status: 503, json: {} });
  });
  await page.route("**/api/v1/hk-matrix/forward", route => body
    ? route.fulfill({ json: body }) : route.fulfill({ status: 503, json: {} }));
  await page.clock.setFixedTime(new Date("2026-12-26T17:00:00+08:00"));
  await page.goto(path);
  await page.getByRole("heading", { name: /已登记 3 组/ }).waitFor();
  assert.equal(paperReads, 0);
  const forward = page.locator(".hf");
  const cards = page.locator(".hf-track");
  assert.equal(await cards.count(), 3);
  assert.equal(await cards.getByText("等待首次信号").count(), 3);
  assert.equal(await forward.getByRole("alert").count(), 0);
  assert(!(await forward.innerText()).includes("0.00%"));
  assert.match(await forward.innerText(), /2026-12-26 16:51/);
  assert.equal(await forward.getByRole("link").getAttribute("href"), "/api/v1/hk-matrix/report");

  Object.assign(published.tracks[0], {
    signalDays: 1, pending: 1, lastSignal: sample.day,
    recent: [{ ...sample, due: "2027-02-05", symbols: ["0700.HK", "0005.HK", "1299.HK", "1211.HK", "0011.HK"] }],
  });
  Object.assign(published.tracks[1], { error: "缺少财报数据" });
  Object.assign(published.tracks[2], {
    signalDays: 1, settled: 2, skipped: 2, lastSignal: sample.day, meanNet: -0.49,
    // A legacy or inconsistent aggregate must not compare 1 reference with 2 outcomes.
    benchmarkCount: 1, zeroRecovery: 1, benchmark: 0.02,
    recent: [
      { ...sample, status: "settled", contract: "01234", net: 0.02, benchmark: 0.02, exit: "2027-01-15" },
      { ...sample, status: "no_entry", contract: "34567", symbols: ["0005.HK"] },
      { ...sample, status: "zero_recovery", symbols: ["0011.HK"], contract: "12345", net: -1 },
      { ...sample, status: "no_contract", symbols: ["1000.HK"] },
    ],
  });
  await page.reload();
  await forward.getByRole("alert").filter({ hasText: "缺少财报数据" }).waitFor();
  assert.equal(await page.locator(".hf tbody tr").count(), 1);
  assert.match(await page.locator(".hf tbody").innerText(), /待结算/);
  assert.equal(await cards.nth(0).locator(".hf-returns dd").first().innerText(), "—");
  assert.deepEqual(await cards.nth(2).locator(".hf-returns dd").allTextContents(), ["-49.00%", "—"]);
  assert.match(await cards.nth(2).innerText(), /对照样本 1 \/ 2.*按零回收 1 笔.*对照数据不全/);
  await page.getByLabel("选择跟踪方向").selectOption("put");
  const rows = page.locator(".hf tbody");
  for (const label of ["01234", "+2.00%", "已结算（顺延）", "未能入场", "按零回收", "-100.00%", "无合格合约"])
    assert((await rows.innerText()).includes(label), label);
  await page.setViewportSize({ width: 390, height: 860 });
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));

  await page.goto("/");
  const link = page.getByRole("link", { name: /港股前瞻跟踪/ });
  await link.getByText(/有数据缺口/).waitFor();
  await link.click();
  await forward.getByRole("heading", { name: /已登记 3 组/ }).waitFor();
  await page.getByRole("button", { name: "正股", exact: true }).click();
  await page.getByText("读取失败，稍后自动重试").waitFor();
  assert(paperReads > 0);
  await page.getByRole("button", { name: "前瞻跟踪" }).click();
  await forward.getByRole("heading", { name: /已登记 3 组/ }).waitFor();
  assert.equal(new URL(page.url()).search, "?view=forward");
  await page.clock.setFixedTime(new Date("2026-12-28T17:00:00+08:00"));
  Object.assign(published.tracks[0], {
    pending: 0, settled: 1, meanNet: 0, benchmark: null,
    recent: [{ ...sample, status: "settled", net: 0, exit: sample.due }],
  });
  await page.reload();
  await forward.getByText(/距上次检查已超过 1 小时/).waitFor();
  assert.deepEqual(await cards.first().locator(".hf-returns dd").allTextContents(), ["0.00%", "—"]);
  assert.equal(await rows.getByText("0.00%", { exact: true }).count(), 1);
  Object.assign(published.tracks[0], { benchmark: 0, benchmarkCount: 1 });
  await page.reload();
  await cards.first().getByText(/对照样本 1 \/ 1/).waitFor();
  assert.deepEqual(await cards.first().locator(".hf-returns dd").allTextContents(), ["0.00%", "0.00%"]);
  await page.goto("/");
  await link.getByText(/超过 1 小时/).waitFor();
  body = { ...published, error: "前瞻采集已超过一小时未更新，请检查定时任务。" };
  await page.goto(path);
  await forward.getByText(/请检查定时任务/).waitFor();
  assert.equal(await forward.getByText(/距上次检查已超过/).count(), 0);
  assert.equal(await cards.count(), 3);
  body = { ...published, reportAvailable: false, tracks: [], registeredAt: null };
  await page.goto(path);
  await forward.getByText(/尚未登记/).waitFor();
  assert.equal(await cards.count(), 0);
  assert.equal(await forward.getByRole("link").count(), 0);
  // Success HTTP status with an incomplete or ill-typed publication is still a read error.
  const [ic, rule, put] = published.tracks;
  for (const malformed of [
    { checkedAt: 123 }, { reportAvailable: "false" }, { tracks: [] }, { tracks: [ic, ic, put] },
    { tracks: [ic, rule, { ...put, benchmarkCount: 3 }] },
    { tracks: [ic, rule, { ...put, settled: "0" }] },
    { tracks: [ic, rule, { ...put, recent: [{ ...sample, status: "constructor" }] }] },
    { tracks: [ic, rule, { ...put, recent: [{ ...sample, day: {} }] }] },
  ]) {
    body = { ...published, ...malformed };
    await page.reload();
    await forward.getByText(/无法读取前瞻记录/).waitFor();
    assert.equal(await cards.count(), 0);
    assert.equal(await forward.getByRole("link").count(), 0);
  }
  body = null;
  await page.reload();
  await forward.getByText(/无法读取前瞻记录/).waitFor();
  assert.equal(await cards.count(), 0);
  // Check the published journal too, including installations without registration.
  await page.unroute("**/api/v1/hk-matrix/forward");
  const actual = await page.request.get("/api/v1/hk-matrix/forward");
  assert(actual.ok());
  const journal = await actual.json();
  await page.reload();
  await forward.getByText(journal.registeredAt ? /已登记 3 组/ : /尚未登记/).waitFor();
  assert.equal(await cards.count(), journal.tracks.length);
  if (journal.reportAvailable) {
    const popup = page.waitForEvent("popup");
    await forward.getByRole("link").click();
    const report = await popup;
    await report.waitForLoadState();
    assert.equal(new URL(report.url()).pathname, "/api/v1/hk-matrix/report");
    assert.match(await report.locator("body").innerText(), /港股/);
    await report.getByRole("button", { name: "正股矩阵" }).click();
    await report.getByLabel("调仓周期").selectOption("20");
    await report.getByRole("button", { name: "轮证检验" }).click();
    // Earlier publications do not need the separate call study.
    if (await report.locator("#callStudy").isVisible()) {
      assert.equal(await report.locator("#aaTable tbody tr").count(), 3);
      assert.equal(await report.locator("#callTable tbody tr").count(), 4);
      assert.match(await report.locator("#aaNote").innerText(), /持至上限 1 笔/);
      await report.locator("#aaPeriod").selectOption("validation");
      assert.match(await report.locator("#aaNote").innerText(), /止损 5 笔/);
      await report.locator("#callFee").selectOption("50");
      assert(await report.locator("#aaStudy").isHidden());
      await report.locator("#callFee").selectOption("300");
      assert(await report.locator("#aaStudy").isVisible());
    }
    await report.locator("#side").selectOption("-1");
    await report.close();
  }
  assert.deepEqual(errors, []);
  console.log("港股独立前瞻、零样本、待结算、异常和手机布局通过");
} finally {
  await browser.close();
}
