// Mock the special-situations API and verify the read-only radar page.
import assert from "node:assert/strict";
import { chromium } from "playwright-core";

const baseURL = process.env.QUANTIT_URL ?? "http://127.0.0.1:8000";
const pick = {
  id: "pick1",
  scan_date: "2026-12-27",
  category: "odd_lot",
  ticker: "ABC",
  company: "ABC Corporation",
  filing_type: "SC TO-I",
  filing_date: "2026-12-20",
  source_url: "https://www.sec.gov/Archives/edgar/data/1/0000000001/abc-sctoi.txt",
  deadline: "2027-01-15",
  expected_close: "2027-01-15",
  market_price: 10,
  offer_or_target_price: 12.5,
  gross_spread_pct: 25,
  estimated_friction_usd: 25,
  net_spread_pct: 22.47,
  net_spread_note: "按 99 股估算，扣摩擦后净额为正。",
  status: "candidate",
  is_daily_pick: true,
  audit: {
    q1_market_price: "扫描日可得市价 10.0000 美元。",
    q2_valuation_basis: "要约收购文件给出的收购价为 12.5 美元。",
    q3_why_spread_persists: "零股优先条款通常只覆盖不足 100 股的持仓。",
    q4_catalyst_timeline: "要约到期或截止日：2027-01-15。",
    q5_downside_if_wrong: "若要约撤回，回撤接近买入后的市价波动。",
    q6_falsifying_evidence: "原文零股或终止条款：Odd Lot Holders who beneficially own fewer than 100 Shares.",
  },
};
const other = {
  ...pick,
  id: "spin1",
  category: "forced_selling",
  ticker: "PAR",
  company: "PARENT HOLDINGS INC.",
  filing_type: "10-12B",
  is_daily_pick: false,
  status: "candidate",
};

const browser = await chromium.launch(process.env.CHROME_PATH
  ? { executablePath: process.env.CHROME_PATH }
  : { channel: "chrome" });
try {
  const page = await browser.newPage({ baseURL, viewport: { width: 1440, height: 940 } });
  page.setDefaultTimeout(30000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/api/v1/special-situations?*", async route => {
    const url = new URL(route.request().url());
    const category = url.searchParams.get("category");
    const items = [pick, other].filter(item => !category || item.category === category);
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        scan_date: "2026-12-27",
        daily_pick: pick,
        empty_reason: null,
        opportunities: items,
        total: items.length,
        last_scan_at: "2026-12-27T08:00:00+00:00",
        note: "仅供事件研究与人工核验，不触发模拟或实盘交易，不改晋级参数",
        empty_day_note: "今日未发现满足硬条件的机会，禁止硬凑",
      }),
    });
  });
  await page.route("**/api/v1/special-situations", async route => {
    if (route.request().url().includes("?")) return route.fallback();
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        scan_date: "2026-12-27",
        daily_pick: pick,
        empty_reason: null,
        opportunities: [pick, other],
        total: 2,
        note: "仅供事件研究与人工核验，不触发模拟或实盘交易，不改晋级参数",
      }),
    });
  });
  const response = await page.goto("/special-situations");
  assert.equal(response.status(), 200);
  await page.getByRole("heading", { name: "特殊情形" }).waitFor();
  await page.getByText("仅供事件研究与人工核验，不触发模拟或实盘交易，不改晋级参数").waitFor();
  await page.getByRole("heading", { name: "ABC · ABC Corporation" }).waitFor();
  await page.getByLabel("类别").selectOption("forced_selling");
  await page.getByText("PAR · PARENT HOLDINGS INC.").waitFor();
  await page.locator(".special-card-toggle").first().click();
  await page.getByText("1. 市场现在给出什么价格？").waitFor();
  await page.getByText("6. 有没有能直接证伪的原文条款？").waitFor();
  await page.getByRole("link", { name: "SEC 原文", exact: true }).waitFor();

  await page.unroute("**/api/v1/special-situations?*");
  await page.unroute("**/api/v1/special-situations");
  await page.route("**/api/v1/special-situations**", async route => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        scan_date: "2026-12-27",
        daily_pick: null,
        empty_reason: "今日未发现满足硬条件的机会，禁止硬凑",
        opportunities: [],
        total: 0,
        note: "仅供事件研究与人工核验，不触发模拟或实盘交易，不改晋级参数",
      }),
    });
  });
  await page.reload();
  await page.getByRole("heading", { name: "今日无合格机会" }).waitFor();
  await page.getByText("今日未发现满足硬条件的机会，禁止硬凑").waitFor();
  assert.deepEqual(errors, []);
  console.log("/special-situations mocked radar ok");
} finally {
  await browser.close();
}
