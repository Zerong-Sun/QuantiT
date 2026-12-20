// Only GET requests. Set R3_REPORT to preview a generated snapshot before API deployment.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { chromium } from "playwright-core";

const baseURL = process.env.QUANTIT_URL ?? "http://127.0.0.1:8000";
const endpoint = "/api/v1/round3";
const browser = await chromium.launch(process.env.CHROME_PATH
  ? { executablePath:process.env.CHROME_PATH } : {channel:"chrome"});
try {
  const page = await browser.newPage({baseURL,viewport:{width:1440,height:1020}});
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  const file = process.env.R3_REPORT;
  const report = file ? JSON.parse(await readFile(file,"utf-8")) : await (await page.request.get(endpoint)).json();
  let failure;
  await page.route("**/api/**", route => {
    const request = route.request();
    if (request.method() !== "GET") {
      errors.push(request.method()+" "+request.url());
      return route.abort();
    }
    if (request.url().endsWith(endpoint)) {
      if (failure) return route.fulfill(failure);
      if (file) return route.fulfill({json:report});
    }
    return route.continue();
  });
  const picker = page.getByLabel("查看方案");
  const chart = page.getByRole("region",{name:"方案表现"});
  const slider = chart.getByRole("slider");
  const verdict = page.getByRole("complementary",{name:"入选方案验收"});
  const button = name => page.getByRole("button",{name,exact:true});
  const noOverflow = async () => assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  const percent = n => (100*n).toFixed(2)+"%";
  for (const [kind,label] of [["equity","美股"],["futures","VX 期货"]]) {
    const study = report.markets[kind];
    const winner = study.models.find(m => m.key===study.winner);
    assert.ok((await page.goto("/round3?market="+kind)).ok());
    await picker.waitFor();
    assert.equal(await button("第三轮验收").getAttribute("aria-current"),"page");
    assert.equal(await button(label).getAttribute("aria-pressed"),"true");
    assert.equal(await picker.inputValue(),study.winner);
    assert.equal(await verdict.locator("h2").innerText(),winner.title);
    assert.equal(await verdict.locator("li").count(),winner.checks.length);
    assert.equal(await verdict.locator("li .r3-no").count(),winner.checks.filter(c=>!c.passed).length);
    assert.equal(await page.locator(".r3-factors tbody tr").count(),study.factors.length);
    assert.equal(await page.locator(".r3-grid>div").last().locator("tbody tr").count(),study.folds.length);
    assert.equal(await page.getByRole("link",{name:/下载逐期账本/}).getAttribute("href"), endpoint+"/"+kind+".csv");
    if (!file) {
      const csv = await page.request.get(endpoint+"/"+kind+".csv");
      assert.ok(csv.ok());
      const n = study.models.reduce((sum,m) => sum+m.validation.n+m.test.n,0);
      assert.equal((await csv.text()).trim().split("\n").length,n+1);
    }
    for (const width of [1440,390]) {
      await page.setViewportSize({width,height:1020});
      await page.evaluate(() => window.scrollTo(0,0));
      if (process.env.R3_SCREENSHOTS) {
        await page.screenshot({path:process.env.R3_SCREENSHOTS+"/"+kind+width+".png",fullPage:true});
      }
      for (const model of study.models) {
        await picker.selectOption(model.key);
        for (const period of ["validation","test"]) {
          const s = model[period];
          await button(period==="validation"?"验证期":"复核期").click();
          assert.equal(await chart.locator("dd").first().innerText(),percent(s.annual));
          assert.equal(await chart.locator("dd").nth(1).innerText(),percent(s.base));
          await slider.press("Home");
          assert.equal(await slider.getAttribute("aria-valuenow"),"0");
          await slider.press("End");
          assert.equal(await slider.getAttribute("aria-valuenow"),String(s.series.length-1));
          await button("回撤").click();
          assert.match(await slider.getAttribute("aria-valuetext"),/回撤.*%/);
          if (s.daily) {
            await button("日度回撤").click();
            assert.equal(await chart.locator("dd").last().innerText(),percent(s.daily.drawdown));
            await slider.press("End");
            assert.equal(await slider.getAttribute("aria-valuenow"),String(s.daily.series.length-1));
            await noOverflow();
          }
          await button("双倍成本").click();
          assert.equal(await chart.locator("dd").first().innerText(),percent(s.stress));
          assert.equal(await chart.locator("dd").nth(1).innerText(),percent(s.stressBase));
          const end = s.series.at(-1);
          assert.ok((await slider.getAttribute("aria-valuetext")).includes(study.benchmark+end.stressBase.toFixed(3)));
          await button("净值").click();
          await chart.locator("summary").click();
          assert.equal(await chart.locator("tbody tr").count(),s.years.length);
          await noOverflow();
          await chart.locator("summary").click();
        }
      }
      const control = study.models.find(m => m.role === "control");
      await page.locator(".r3-matrix").getByRole("button",{name:control.title,exact:true}).click();
      await button("验证期").click();
      await page.reload();
      await picker.waitFor();
      assert.equal(await picker.inputValue(),control.key);
      assert.equal(await button("验证期").getAttribute("aria-pressed"),"true");
      await button("查看入选方案的复核曲线").click();
      assert.equal(await picker.inputValue(),study.winner);
      assert.equal(await button("复核期").getAttribute("aria-pressed"),"true");
      await noOverflow();
    }
    console.log(kind,study.models.length,"models, chart, checks, deep links and mobile passed");
  }
  await button("美股").click();
  assert.equal(await picker.inputValue(),report.markets.equity.winner);
  await page.getByRole("link",{name:/现有模拟账户/}).click();
  const entry = page.getByRole("link",{name:/第三轮验收/});
  await entry.waitFor();
  await entry.click();
  await picker.waitFor();
  failure={status:503,json:{detail:"验收数据尚未发布"}};
  await page.reload();
  await page.getByRole("alert").filter({hasText:"尚未发布"}).waitFor();
  failure={status:200,json:{markets:{}}};
  await button("重试").click();
  await page.getByRole("alert").filter({hasText:"快照不完整"}).waitFor();
  failure=undefined;
  await button("重试").click();
  await picker.waitFor();
  assert.deepEqual(errors,[]);
  console.log("Third round passed:",report.version);
} finally { await browser.close(); }
