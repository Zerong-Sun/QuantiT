// Run with node tests/factor-lab.mjs against the built local paper terminal.
import assert from "node:assert/strict";
import { chromium } from "playwright-core";

const browser = await chromium.launch(process.env.CHROME_PATH
  ? {executablePath:process.env.CHROME_PATH} : {channel:"chrome"});
try {
  const page = await browser.newPage({baseURL:process.env.QUANTIT_URL ?? "http://127.0.0.1:8000"});
  const errors = [];
  page.setDefaultTimeout(60000);
  page.on("pageerror", e=>errors.push(e.message));
  page.on("request", r=>{if(r.method()!=="GET") errors.push(r.method()+" "+r.url());});
  const r = await page.goto("/factor-lab");
  assert.equal(r.status(),200);
  const root = page.locator(".factor-lab");
  const chart = root.locator(".fl-plot svg");
  const click = name=>root.getByRole("button",{name,exact:typeof name==="string"}).click();
  await chart.waitFor();
  await click("回撤");
  await click("月收益");
  await root.getByLabel("策略分析区间").selectOption("近12个月");
  const stress = root.getByLabel("双倍交易成本",{exact:true});
  if (await stress.count()) await stress.check();
  await chart.press("Home");
  assert.equal(await chart.getAttribute("aria-valuenow"),"0");
  await click(/^因子库/);
  const search = root.getByLabel("搜索研究目录");
  await search.fill("missing-factor-8dda2890");
  await root.getByText(/没有匹配项/).waitFor();
  await search.clear();
  await root.getByLabel("仅看训练期入选").check();
  await root.getByLabel("研究市场").selectOption("us");
  await root.locator(".fl-groups").waitFor();
  await chart.waitFor();
  assert.ok(await root.locator(".fl-list button").count() <= 22);
  await page.setViewportSize({width:390,height:844});
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth));
  await root.getByLabel("仅看训练期入选").uncheck();
  await root.getByLabel("研究市场").selectOption("");
  const category = root.getByLabel("研究分类");
  if (await category.locator("option").filter({hasText:"Alpha158"}).count()) {
    await category.selectOption("Alpha158");
    await click("月度 Rank IC");
    await chart.waitFor();
    await click("截面中位数");
    await chart.waitFor();
  }
  await click(/^开源项目/);
  await root.getByLabel("搜索研究目录").fill("qlib");
  await root.locator("article a[href^='https://']").waitFor();
  assert.match(await root.locator("article").innerText(),/qlib/i);
  await page.route("**/api/v1/factor-lab",route=>route.fulfill({status:503,body:"test"}));
  await page.reload();
  await root.getByRole("alert").waitFor();
  await page.unroute("**/api/v1/factor-lab");
  await click("重试");
  await chart.waitFor();
  await page.locator(".subpages").getByText("策略与股票池").click();
  await page.waitForURL("**/library");
  await page.locator(".pages").getByText("策略研究").click();
  await page.waitForURL("**/factor-lab");
  await chart.waitFor();
  assert.deepEqual(errors,[]);
  console.log("因子研究室验收通过");
} finally {
  await browser.close();
}
