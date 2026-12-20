// QUANTIT_URL can target Vite. RISK_REPORT previews a read-only JSON export before deployment.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { chromium } from "playwright-core";

const baseURL = process.env.QUANTIT_URL ?? "http://127.0.0.1:8000";
const endpoint = "/api/v1/equity-risk";
const browser = await chromium.launch(process.env.CHROME_PATH
  ? { executablePath: process.env.CHROME_PATH } : { channel:"chrome" });
try {
  const page = await browser.newPage({baseURL,viewport:{width:1440,height:1020}});
  page.setDefaultNavigationTimeout(90000);
  const errors = [];
  page.on("pageerror",e => errors.push(e.message));
  const file = process.env.RISK_REPORT;
  const report = file ? JSON.parse(await readFile(file,"utf-8")) : await (await page.request.get(endpoint)).json();
  const supplement = !file && await page.request.get(endpoint+"/recovery");
  const recovery = supplement && supplement.ok() ? await supplement.json() : null;
  let failure, missingRecovery = !!file;
  await page.route("**/api/**",route=>{
    const request = route.request();
    if (request.method()!=="GET") {
      errors.push(request.method()+" "+request.url());
      return route.abort();
    }
    if (request.url().endsWith(endpoint)) {
      if (failure) return route.fulfill(failure);
      if (file) return route.fulfill({json:report});
    }
    if (missingRecovery && request.url().endsWith(endpoint+"/recovery")) {
      return route.fulfill({status:404,json:{detail:"尚未发布"}});
    }
    return route.continue();
  });
  const picker = page.getByLabel("仓位规则");
  const date = page.getByLabel("回放日",{exact:true});
  const button = name => page.getByRole("button",{name,exact:true});
  const chart = page.getByRole("slider",{name:"逐日回放"});
  const review = page.getByRole("region",{name:"入选方案验收"});
  const pct = n => (n*100).toFixed(2)+"%";
  const fits = async () => assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.ok((await page.goto("/equity-risk")).ok());
  await picker.waitFor();
  assert.equal(await button("美股仓位风控").getAttribute("aria-current"),"page");
  assert.equal(await picker.inputValue(),report.winner);
  assert.equal(await review.locator("li").count(),report.gates.length);
  assert.equal(await review.locator(".er-fail").count(),report.gates.filter(g=>!g.pass).length);
  assert.equal(await page.getByRole("link",{name:/下载逐日账本/}).getAttribute("href"),endpoint+"/ledger.csv");
  if (!file) {
    const csv = await page.request.get(endpoint+"/ledger.csv");
    assert.ok(csv.ok());
    const n = Object.values(report.stages).flatMap(s=>Object.values(s.daily)).reduce((sum,rows)=>sum+rows.length,0);
    assert.equal((await csv.text()).trim().split("\n").length,1+n);
    if (recovery) {
      assert.equal(recovery.baseVersion,report.version);
      const proxy = await (await page.request.get(endpoint+"/proxy")).json();
      const extra = page.locator(".er-recovery");
      await extra.locator("summary").click();
      const table = page.getByRole("table",{name:"恢复仓位比较"});
      assert.equal(await table.locator("tbody tr").count(),4);
      assert.equal(await table.locator("tbody tr").last().locator("td").nth(1).innerText(),
        pct(recovery.stages.test.recovery.annual));
      await extra.locator(".er-warning").waitFor();
      const warning = await extra.locator(".er-warning").innerText();
      for (const key of ["vol","recovery"]) assert.ok(warning.includes(pct(proxy.metrics[key].drawdown)));
      const link = await extra.getByRole("link").getAttribute("href");
      assert.equal(link,endpoint+"/recovery/ledger.csv");
      const ledger = await page.request.get(link);
      assert.ok(ledger.ok());
      assert.equal((await ledger.text()).trim().split("\n").length,
        1+report.stages.validation.daily.full.length+report.stages.test.daily.full.length);
    }
  }
  for (const width of [1440,390]) {
    await page.setViewportSize({width,height:1020});
    if (process.env.RISK_SCREENSHOTS) {
      await page.evaluate(()=>window.scrollTo(0,0));
      await page.screenshot({path:process.env.RISK_SCREENSHOTS+"/risk"+width+".png",fullPage:true});
    }
    for (const [period,label] of [["validation","验证期"],["test","复核期"]]) {
      const stage = report.stages[period];
      await button(label).click();
      assert.equal(await date.inputValue(),stage.metrics.full.trough);
      for (const key of Object.keys(report.models)) {
        await picker.selectOption(key);
        const m = stage.metrics[key], rows = stage.daily[key];
        assert.deepEqual(await page.locator(".er .fl-stats dd").allTextContents(),
          [m.annual,m.drawdown,m.exposure,m.volatility].map(pct));
        assert.equal(await chart.locator("svg").count(),3);
        await chart.press("Home");
        assert.equal(await date.inputValue(),stage.start);
        await chart.press("ArrowRight");
        assert.equal(await date.inputValue(),rows[1].date);
        const row = page.getByRole("table",{name:"同日对比"}).locator("tbody tr").first();
        assert.deepEqual(await row.locator("td").allTextContents(),[report.models[key].name,
          (rows[1].exposure*100).toFixed(1)+"%",rows[1].nav.toFixed(3),pct(rows[1].drawdown)]);
        await chart.press("End");
        assert.equal(await date.inputValue(),stage.end);
        assert.match(await chart.getAttribute("aria-valuetext"),/股票仓位 0.00%/);
        await button("本方案谷底 "+m.trough).click();
        assert.equal(await date.inputValue(),m.trough);
        await fits();
      }
      await picker.selectOption(report.winner);
      for (const e of stage.events) {
        await button(e.year+" 年压力区间").click();
        assert.equal(await date.inputValue(),e.trough);
        const series = e.models[report.winner];
        const episode = page.getByRole("table",{name:"压力区间对比"}).locator("tbody tr").first();
        assert.equal(await episode.locator("td").nth(1).textContent(),pct(series.loss));
        assert.equal(await episode.locator("td").nth(3).textContent(),pct(series.rebound));
        if (series.halfDate) {
          await episode.getByRole("button").click();
          assert.equal(await date.inputValue(),series.halfDate);
        }
        await chart.press("Home");
        assert.equal(await date.inputValue(),e.peak);
        await chart.press("End");
        assert.equal(await date.inputValue(),e.end);
        await fits();
        await button("全阶段").click();
      }
    }
    console.log("Sizing, timing, drawdowns and stress windows passed",width);
  }
  await page.getByRole("region",{name:"两阶段对比"}).getByRole("button",{name:report.models.fixed.name}).click();
  await button("验证期").click();
  await page.reload();
  await picker.waitFor();
  assert.equal(await picker.inputValue(),"fixed");
  assert.equal(await button("验证期").getAttribute("aria-pressed"),"true");
  await button("查看入选方案的复核曲线").click();
  assert.equal(await picker.inputValue(),report.winner);
  assert.equal(await button("复核期").getAttribute("aria-pressed"),"true");
  failure={status:503,json:{detail:"缺少研究数据"}};
  await page.reload();
  await page.getByRole("alert").filter({hasText:"缺少研究数据"}).waitFor();
  failure={status:200,json:{version:"test"}};
  await button("重试").click();
  await page.getByRole("alert").filter({hasText:"快照不完整"}).waitFor();
  failure=undefined;
  missingRecovery=true;
  const missing=page.waitForResponse(response=>response.url().endsWith(endpoint+"/recovery")&&response.status()===404);
  await button("重试").click();
  await picker.waitFor();
  await missing;
  assert.equal(await page.locator(".er-recovery").count(),0);
  assert.deepEqual(errors,[]);
  console.log("Read-only research view passed",report.version);
} finally { await browser.close(); }
