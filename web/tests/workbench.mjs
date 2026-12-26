// Run against a local built terminal. Never submit an order or change the scheduler.
import assert from "node:assert/strict";
import { chromium } from "playwright-core";

const baseURL = process.env.QUANTIT_URL ?? "http://127.0.0.1:8000";
const browser = await chromium.launch(process.env.CHROME_PATH
  ? { executablePath: process.env.CHROME_PATH }
  : { channel: "chrome" });
try {
  const page = await browser.newPage({ baseURL, viewport: { width: 1440, height: 940 } });
  page.setDefaultTimeout(60000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  const orders = [];
  page.on("request", request => {
    if (request.method() === "POST" && request.url().endsWith("/orders")) orders.push(request.url());
  });
  const open = async (path, selector) => {
    const start = Date.now();
    const response = await page.goto(path);
    assert.equal(response.status(), 200, path);
    await page.locator(selector).first().waitFor();
    console.log(path, Date.now() - start, "ms");
  };
  await open("/", ".strategy-card");
  assert.deepEqual(await page.locator(".pages button").allTextContents(),
    ["组合监控", "市场观察", "模拟交易", "策略研究"]);
  await open("/runtime", ".runtime-board");
  await page.getByRole("heading", {name:"自动运行与提醒"}).waitFor();
  await open("/coverage", "tbody tr");
  await open("/compare", "tbody tr");
  assert.equal(await page.locator("tbody tr").count(), 5);
  await open("/library", ".strategy-tabs button");
  await open("/portfolio", ".metric-grid");
  await page.locator(".trend-markets button").nth(2).waitFor();
  await page.locator(".trend-books summary").click();
  await page.locator(".trend-books").getByText("股票池", {exact:true}).click();
  for (const account of await page.locator(".trend-markets button").all()) {
    await account.click();
    assert.equal(await page.locator(".trend-books tbody tr").count(), 20);
  }
  await page.locator(".trend-books").getByText("买卖记录", {exact:true}).click();
  assert.ok(await page.locator(".trend-books tbody tr").count() > 0);
  await open("/history", ".history-panel");
  await open("/observatory", ".observatory-panel");
  await open("/research", "main");
  await open("/indices", "canvas");
  await open("/watchlist", "tbody tr");
  assert.equal(await page.locator("tbody tr").count(), 123);
  await page.getByLabel("观察范围").selectOption("blue");
  await page.locator("tbody tr").nth(50).waitFor();
  assert.equal(await page.locator("tbody tr").count(), 51);
  await page.getByLabel("市场", {exact:true}).selectOption("us");
  assert.equal(await page.locator("tbody tr").count(), 24);
  await page.getByLabel("市场", {exact:true}).selectOption("hk");
  assert.equal(await page.locator("tbody tr").count(), 27);
  await page.getByLabel("主营行业").selectOption({label:"银行"});
  assert.ok(await page.locator("tbody tr").count() > 0);
  await page.getByLabel("市场", {exact:true}).selectOption("");
  await page.getByLabel("主营行业").selectOption("");
  await page.getByLabel("多项式 40/阶2 + 因果 SG 21/阶3").check();
  await page.locator("tbody button").first().click();
  await page.locator(".watch-detail").getByText("因果 SG 21/阶3", {exact:true}).waitFor();
  await page.getByRole("button", {name:"小时线",exact:true}).click();
  await page.locator(".watch-detail").getByText(/纽约时间/).waitFor();
  await page.locator(".watch-detail canvas").first().waitFor();
  await page.getByLabel("市场", {exact:true}).selectOption("hk");
  await page.locator("tbody button").first().click();
  await page.getByRole("button", {name:"小时线",exact:true}).click();
  await page.locator(".watch-detail").getByText(/香港时间/).waitFor();
  await page.locator(".pair-builder summary").click();
  await page.getByLabel("比较线 B窗口").fill("22");
  assert.ok(await page.getByText("加入并刷新").isDisabled());
  await page.getByLabel("比较线 B窗口").fill("23");
  await page.getByLabel("基准线 A类型").selectOption("ema");
  await page.getByLabel("基准线 A窗口").fill("36");
  const saved = page.waitForResponse(r => r.url().includes("refresh?method=pair_ema_36_0_savgol_23_3"));
  await page.getByText("加入并刷新").click();
  assert.ok((await saved).ok());
  await page.locator("tbody button").first().click();
  await page.getByRole("button", {name:"小时线",exact:true}).click();
  await page.locator(".watch-detail").getByText("因果 SG 23/阶3", {exact:true}).waitFor();
  await page.locator(".watch-detail").getByText(/香港时间/).waitFor();
  const custom = page.waitForRequest(req => req.url().endsWith("/trendlines/compute"));
  await page.getByRole("button", {name:"进入模拟交易",exact:true}).click();
  const body = (await custom).postDataJSON();
  assert.equal(body.interval, "1h");
  assert.deepEqual(body.selection, [
    {id:"ema",params:{fast:36,single:1}}, {id:"savgol",params:{window:23,degree:3,causal:1}}
  ]);
  await open("/watchlist", "tbody tr");
  await page.getByRole("button", {name:"移除EMA 36 + 因果 SG 23/阶3"}).click();
  await page.getByLabel("观察范围").selectOption("trend");
  await page.locator("tbody tr").nth(59).waitFor();
  await page.getByLabel("EMA 8 / 30").check();
  await page.getByLabel("SMA 50 / 200").check();
  await page.getByRole("button", {name:"刷新信号"}).click();
  await page.getByText(/已检查所选方法/).waitFor();
  await page.getByLabel("仅同日买卖一致").check();
  await page.getByLabel("仅同日买卖一致").uncheck();
  await page.getByLabel("查看方法").selectOption("poly");
  await page.getByLabel("观察范围").selectOption("original");
  await page.locator("tbody tr").nth(122).waitFor();
  await page.getByLabel("市场", {exact:true}).selectOption("us");
  assert.equal(await page.locator("tbody tr").count(), 5);
  await page.locator("tbody button").first().click();
  await page.locator(".watch-detail canvas").first().waitFor();
  const selection = page.waitForRequest(req => req.url().endsWith("/trendlines/compute"));
  await page.getByRole("button", {name:"进入模拟交易",exact:true}).click();
  const indicators = (await selection).postDataJSON().selection;
  assert.deepEqual(indicators.map(i => i.id).sort(), ["polyreg", "savgol"]);
  assert.equal(indicators.find(i => i.id === "savgol").params.causal, 1);
  await page.locator(".quote-bar .last strong").filter({hasText:/[0-9]/}).waitFor();

  const fold = page.locator(".trend-fold");
  assert.equal(await fold.locator(".trend-panel").isVisible(), false);
  await fold.locator("summary").click();
  await fold.locator(".trend-panel").waitFor();
  await fold.locator("summary").click();
  await page.locator(".book-ledger").getByText("估值日", {exact:true}).waitFor();
  // A quote outage must leave the chart readable and both order buttons disabled.
  await page.route("**/api/v1/quote?*", route => route.fulfill({status:503,json:{detail:"test outage"}}));
  await open("/desk", ".quote-error");
  await page.locator(".chart-host canvas").first().waitFor();
  assert.equal(await page.locator(".sides button:disabled").count(), 2);
  await page.unroute("**/api/v1/quote?*");
  await page.getByRole("button",{name:"重新加载",exact:true}).click();
  await page.locator(".quote-bar .last strong").filter({hasText:/[0-9]/}).waitFor();

  // Hold an older search until the next search has already selected JNJ.
  const input = page.getByLabel("标的代码");
  const submit = page.locator(".search button");
  let release;
  const delayed = new Promise(resolve => { release = resolve; });
  await page.route("**/api/v1/search?*", async route => {
    const symbol = new URL(route.request().url()).searchParams.get("q");
    if (symbol === "PG") await delayed;
    await route.fulfill({ json: [{ symbol }] });
  });
  await input.fill("PG");
  const firstSearch = page.waitForRequest("**/search?*q=PG");
  await submit.click();
  await firstSearch;
  await input.fill("JNJ");
  const nextQuote = page.waitForRequest("**/quote?*symbol=JNJ*");
  await submit.click();
  await nextQuote;
  release();
  await page.locator(".quote-bar .last strong").filter({ hasText: /[0-9]/ }).waitFor();
  assert.equal(await input.inputValue(), "JNJ");

  // A stale buy and a failed row must not appear among current triggers.
  const row = {market:"cn",symbol:"000333.SZ",asof:"2026-01-01",action:"buy",action_label:"买入",
    stale:true, change:"新增", basis:"test"};
  await page.route("**/watchlist/snapshot", route => route.fulfill({json:{
    items:[row,{...row,symbol:"601318.SS",stale:false}], running:false, done:2,
    errors:{"601318.SS":"test failure"}
  }}));
  await page.setViewportSize({width:390,height:844});
  await open("/watchlist", "tbody tr");
  await page.getByText("历史信号",{exact:true}).waitFor();
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),true);
  await page.getByLabel("信号",{exact:true}).selectOption("buy");
  assert.equal(await page.locator("tbody tr").count(),0);
  await page.getByLabel("信号",{exact:true}).selectOption("stale");
  assert.equal(await page.locator("tbody tr").count(),1);
  assert.deepEqual(errors, []);
  assert.deepEqual(orders, []);
  console.log("工作台验收通过");
} finally {
  await browser.close();
}
