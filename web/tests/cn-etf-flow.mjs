// Mock the T+1 ETF flow API and verify the empty state and a classified day.
import assert from "node:assert/strict";
import { mkdirSync } from "node:fs";
import { chromium } from "playwright-core";

const baseURL = process.env.QUANTIT_URL ?? "http://127.0.0.1:8000";
const shots = process.env.QUANTIT_SCREENSHOT_DIR ?? "/opt/cursor/artifacts";
mkdirSync(shots, { recursive: true });

const roster = [
  ["510300", "沪深300ETF华泰柏瑞", "华泰柏瑞", "沪深300"],
  ["510330", "沪深300ETF华夏", "华夏", "沪深300"],
  ["510310", "沪深300ETF易方达", "易方达", "沪深300"],
  ["159919", "沪深300ETF嘉实", "嘉实", "沪深300"],
  ["510050", "上证50ETF华夏", "华夏", "上证50"],
  ["510500", "中证500ETF南方", "南方", "中证500"],
  ["512100", "中证1000ETF南方", "南方", "中证1000"],
  ["159845", "中证1000ETF华夏", "华夏", "中证1000"],
  ["588000", "科创50ETF华夏", "华夏", "科创50"],
  ["159915", "创业板ETF易方达", "易方达", "创业板指"],
].map(([code, name, manager, index_group], index) => ({
  code, name, manager, index_group,
  flow_yi: null,
  sync_flag: false,
  sync_side: "none",
  missing: true,
  _index: index,
}));

const note = "只读观察 A 股宽基 ETF 的 T+1 收盘份额与净申赎。不触发模拟或实盘交易，不改 cn（durable_range_v2）或已退役 cn_etf，不写晋级参数。";
const source = "分类阈值、60 日 Z-score 与跨管理人同步规则来自 XH-Mushi/national-team-etf-monitor，经作者同意移植。不含盘中分钟抓取、推送和稀有事件打分。";

const empty = {
  synced: false,
  flows_known: false,
  empty_reason: "尚未同步 T+1 收盘份额。空库不会补造资金流。",
  latest: null,
  etfs: roster.map(({ _index, ...row }) => row),
  events: [],
  last_sync_at: null,
  last_error: null,
  akshare_installed: false,
  note,
  source_note: source,
  attribution: "XH-Mushi/national-team-etf-monitor",
  thresholds: { min_sync_managers: 3, min_sync_etfs: 4, manager_count: 5, etf_count: 10, cooldown_days: 5 },
};

const populatedEtfs = roster.map(({ _index, code, name, manager, index_group }) => {
  const synced = ["510300", "510330", "510500", "159919"].includes(code);
  return {
    code, name, manager, index_group,
    flow_yi: synced ? 10 : 0.5,
    sync_flag: synced,
    sync_side: synced ? "buy" : "none",
    missing: false,
  };
});

const populated = {
  ...empty,
  synced: true,
  flows_known: true,
  empty_reason: null,
  akshare_installed: true,
  last_sync_at: "2026-12-26T16:30:00+08:00",
  etfs: populatedEtfs,
  latest: {
    trade_date: "2026-12-26",
    behavior_code: "defense",
    behavior: "防守托底型",
    total_flow_yi: 42.5,
    flow_zscore: 2.41,
    buy_mgr_cnt: 4,
    buy_etf_cnt: 4,
    sell_mgr_cnt: 0,
    sell_etf_cnt: 0,
    hs300_ret1: -1.2,
    event_kept: true,
    cooldown_active: false,
    cooldown_label: "记为新的独立事件",
    summary: "2026-12-26 盘后确认：【防守托底型】，核心宽基合计净申赎 +42.50 亿元（60 日 Z=+2.41），申购同步 4/5 家、4/10 只，赎回同步 0/5 家、0/10 只，沪深300 -1.20%。",
  },
  events: [
    {
      trade_date: "2026-12-18",
      behavior_code: "rotation",
      behavior: "常态化调仓/结构轮动型",
      total_flow_yi: 16.2,
      flow_zscore: 0.42,
      event_kept: true,
      cooldown_active: false,
      cooldown_label: "记为新的独立事件",
    },
    {
      trade_date: "2026-12-26",
      behavior_code: "defense",
      behavior: "防守托底型",
      total_flow_yi: 42.5,
      flow_zscore: 2.41,
      event_kept: true,
      cooldown_active: false,
      cooldown_label: "记为新的独立事件",
    },
  ],
};

function json(body) {
  return {
    status: 200,
    contentType: "application/json",
    body: JSON.stringify(body),
  };
}

const browser = await chromium.launch(process.env.CHROME_PATH
  ? { executablePath: process.env.CHROME_PATH }
  : { channel: "chrome" });
try {
  const page = await browser.newPage({ baseURL, viewport: { width: 1440, height: 1000 } });
  page.setDefaultTimeout(30000);
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.route("**/api/v1/markets", (route) => route.fulfill(json([])));
  await page.route("**/api/v1/runner", (route) => route.fulfill(json({ running: false })));
  await page.route("**/api/v1/cn-etf-flow", (route) => route.fulfill(json(empty)));
  await page.route("**/api/v1/cn-etf-flow/sync", (route) => route.fulfill(json(empty)));

  const response = await page.goto("/cn-etf-flow");
  assert.equal(response.status(), 200);
  await page.getByRole("heading", { name: "宽基 ETF 资金" }).waitFor();
  await page.getByRole("heading", { name: "尚未同步 T+1 收盘份额" }).waitFor();
  await page.getByText("空库不会补造资金流。").waitFor();
  await page.getByText("不写晋级参数。").waitFor();
  await page.getByRole("cell", { name: "510300" }).waitFor();
  await page.getByRole("cell", { name: "沪深300ETF华泰柏瑞" }).waitFor();
  assert.equal(await page.getByText("+42.50").count(), 0);
  await page.screenshot({ path: `${shots}/cn-etf-flow-empty.png`, fullPage: true });

  await page.unroute("**/api/v1/cn-etf-flow");
  await page.unroute("**/api/v1/cn-etf-flow/sync");
  await page.route("**/api/v1/cn-etf-flow", (route) => route.fulfill(json(populated)));
  await page.route("**/api/v1/cn-etf-flow/sync", (route) => route.fulfill(json(populated)));
  await page.reload();
  await page.getByRole("heading", { name: "防守托底型" }).waitFor();
  await page.getByText("申购同步 4/5 家 · 4/10 只").waitFor();
  await page.getByText("记为新的独立事件").first().waitFor();
  await page.getByText("2026-12-18").waitFor();
  await page.getByRole("cell", { name: "创业板ETF易方达" }).waitFor();
  const tableText = await page.locator(".cn-flow-table tbody").innerText();
  assert.ok(tableText.includes("+10.00"), tableText);
  assert.ok(tableText.includes("申购"), tableText);
  assert.ok(tableText.includes("+0.50"), tableText);
  await page.getByText("+42.50").first().waitFor();
  await page.screenshot({ path: `${shots}/cn-etf-flow-populated.png`, fullPage: true });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("heading", { name: "防守托底型" }).waitFor();
  await page.getByRole("columnheader", { name: "净申赎（亿元）" }).waitFor();
  await page.screenshot({ path: `${shots}/cn-etf-flow-mobile.png`, fullPage: true });
  assert.deepEqual(errors, []);
  console.log("/cn-etf-flow empty and populated states ok");
} finally {
  await browser.close();
}
