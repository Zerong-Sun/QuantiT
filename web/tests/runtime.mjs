// Run with node tests/runtime.mjs. Uses fixture payloads so a fresh clone can still check the page.
import assert from "node:assert/strict";
import { chromium } from "playwright-core";

const payload = {
  generated_at: "2026-12-25T00:00:00+00:00",
  timezone: "Asia/Shanghai",
  us_book_auto: false,
  runner: { connected: true, running: true, last_tick: "2026-12-24T08:00:00Z", auto_books: ["us", "hk", "hk_theme", "cn"] },
  roles: {
    automatic: "自动任务会写快照或模拟账户。",
    reminder: "提醒任务只读已有账本和快照并生成报告。",
  },
  jobs: [{
    id: "com.quantit.paper", name: "交易台主调度", writes: "模拟账户评估与成交",
    cadence: "主服务常驻", launchd_status: { available: false, state: "unknown", detail: "当前环境不是 macOS" },
  }],
  strategies: [{
    id: "us", name: "US quality TSMOM", family: "desk", role: "automatic", job: "com.quantit.paper",
    market_condition: "质量股票池中的中期趋势延续", writes_accounts: true, page: "desk",
    return: { kind: "desk_paper", equity: 100000, capital: 100000, total_return: 0, asof: null, currency: "USD", valuation_complete: true, note: "当前无持仓" },
  }, {
    id: "equity-v1-momentum", name: "跳月动量", family: "strategy-paper", role: "automatic", job: "com.quantit.strategy-paper",
    market_condition: "趋势延续", writes_accounts: true, page: "strategy-paper",
    return: { kind: "forward_paper", equity: null, capital: 100000, total_return: null, asof: null, currency: "USD", valuation_complete: false, note: "本机尚未发布该前瞻账快照。" },
  }],
  reminders: [{
    id: "hk-open", name: "港股开盘提醒", times: ["交易日 09:35"], weekdays: "港股交易日",
    related: ["hk"], purpose: "开盘后只读报告", role: "reminder", timezone: "Asia/Shanghai",
    writes_accounts: false, read_only: true,
    return: { kind: "none", equity: null, capital: null, total_return: null, asof: null, currency: null, valuation_complete: true, note: "提醒任务不维护独立收益账本。" },
  }],
  news: {
    available: false, empty: true, items: [], total: 0, last_refresh_at: null,
    note: "新闻与政策仅作宏观背景，不进入策略参数、晋级或模拟账户。",
    empty_reason: "本地新闻政策库尚未建立或为空。",
  },
  limitations: ["自动任务写快照或模拟账户；提醒任务只读并出报告。"],
};

const browser = await chromium.launch(process.env.CHROME_PATH
  ? { executablePath: process.env.CHROME_PATH }
  : { channel: "chrome" });
try {
  const page = await browser.newPage({ baseURL: process.env.QUANTIT_URL ?? "http://127.0.0.1:8000" });
  const errors = [];
  page.setDefaultTimeout(30000);
  page.on("pageerror", error => errors.push(error.message));
  page.on("request", request => {
    if (request.method() !== "GET") errors.push(request.method() + " " + request.url());
  });
  await page.route("**/api/v1/runtime-status", route => route.fulfill({ json: payload }));
  const response = await page.goto("/runtime");
  assert.equal(response.status(), 200);
  const root = page.locator(".runtime-board");
  await root.getByRole("heading", { name: "自动运行与提醒" }).waitFor();
  await root.getByText("自动任务会写快照或模拟账户。").waitFor();
  await root.getByText("提醒任务只读已有账本和快照并生成报告。").waitFor();
  await root.getByText("港股开盘提醒").waitFor();
  await root.getByText("本机尚未发布该前瞻账快照。").waitFor();
  await root.getByText("本地新闻政策库尚未建立或为空。").waitFor();
  await root.getByLabel("按角色筛选").selectOption("automatic");
  assert.equal(await root.locator("table[aria-label], .rb-table").count() > 0, true);
  await page.unroute("**/api/v1/runtime-status");
  await page.route("**/api/v1/runtime-status", route => route.fulfill({
    json: {
      ...payload,
      news: {
        ...payload.news,
        available: true,
        empty: false,
        total: 1,
        empty_reason: null,
        items: [{
          id: "n1", title: "议息窗口", summary: "仅作背景", category: "macro", market: "US",
          source: "desk", url: "", published_at: "2026-12-24", fetched_at: "2026-12-24T00:00:00Z",
        }],
      },
    },
  }));
  await page.reload();
  await root.getByText("议息窗口").waitFor();
  await root.getByText("仅供对照，不驱动策略").waitFor();
  await page.setViewportSize({ width: 390, height: 844 });
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  assert.deepEqual(errors, []);
  console.log("自动与提醒页验收通过");
} finally {
  await browser.close();
}
