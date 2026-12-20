import assert from "node:assert/strict";
import { chromium } from "playwright-core";
const baseURL = process.env.QUANTIT_URL ?? "http://127.0.0.1:8000";
const endpoint = "/api/v1/system-risk";
const browser = await chromium.launch(process.env.CHROME_PATH ? {executablePath:process.env.CHROME_PATH}:{channel:"chrome"});
try {
  const page=await browser.newPage({baseURL});
  const errors=[];
  page.on("pageerror",e=>errors.push(e.message));
  const report=await (await page.request.get(endpoint)).json();
  const button=name=>page.getByRole("button",{name,exact:true});
  const check=async()=>assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
  const wait=async()=>await page.getByRole("heading",{name:"系统风险与宏观事件"}).waitFor();
  const snap=async name=>{if(process.env.RISK_SCREENSHOTS) await page.screenshot({path:process.env.RISK_SCREENSHOTS+"/"+name+".png",fullPage:true});};
  let broken=false;
  await page.route("**/api/**",route=>{
    if(route.request().method()!=="GET"){errors.push(route.request().url());return route.abort();}
    if(broken && route.request().url().endsWith(endpoint))return route.fulfill({json:{version:"bad"}});
    return route.continue();
  });
  for (const width of [1440,390]){
    await page.setViewportSize({width,height:950});
    await page.goto("/system-risk");
    await wait();
    assert.equal(await button("系统风险与宏观事件").getAttribute("aria-current"),"page");
    assert.equal(await page.locator(".sr-study .er-analysis li").count(),report.gates.length);
    await check();await snap("risk"+width);
    for(const [stage,title] of [["validation","验证期"],["test","复核期"]]){
      await button(title).click();
      const s=report.stages[stage];
      assert.equal(await page.locator(".sr-study .fl-stats dd").first().innerText(),(s.metrics.budget.annual*100).toFixed(2)+"%");
      const day=page.getByLabel("回放日",{exact:true});
      const slider=page.getByLabel("回放进度");
      await slider.press("Home");assert.equal(await day.inputValue(),s.start);
      await slider.press("End");assert.equal(await day.inputValue(),s.end);
      for(const e of s.events){
        await button(e.year+" 年内满仓谷底").click();assert.equal(await day.inputValue(),e.trough);
      }
    }
    await button("选举与半年窗口").click();await check();await snap("politics"+width);
    const table=page.getByRole("table",{name:"政治事件窗口"});
    assert.equal(await table.locator("tbody tr").count(),3);
    assert.ok((await table.innerText()).includes("2021-01-20"));
    await button("总统选举 · 17").click();
    assert.equal(await table.locator("tbody tr").count(),17);
    await button("跨市场事件").click();await check();
    const events=page.getByRole("table",{name:"跨市场事件"});
    assert.equal(await events.locator("tbody tr").count(),report.events.cases.length);
    await button("中东").click();assert.equal(await events.locator("tbody tr").count(),4);await snap("events"+width);
    const pre=page.getByLabel("事件前的宏观数据");
    assert.ok((await page.locator(".sr-before").innerText()).includes("霍尔木兹油轮"));
    await pre.selectOption("3");assert.ok((await page.locator(".sr-before").innerText()).includes("未纳入"));
    await button("油企规划").click();assert.equal(await events.locator("tbody tr").count(),8);
    await button("宏观预测检验").click();await check();await snap("factors"+width);
    assert.equal(await page.locator(".sr-study tbody tr").count(),6);
    await button("验证期").click();assert.equal(await page.locator(".sr-study tbody tr").count(),3);
    await page.reload();await wait();assert.equal(await button("宏观预测检验").getAttribute("aria-pressed"),"true");
  }
  for(const key of ["ledger","weights","cases","politics","macroScores"]){
    const csv=await page.request.get(endpoint+"/"+key+".csv");
    assert.ok(csv.ok());assert.equal((await csv.text()).trim().split("\n").length-1,report.tables[key].rows);
  }
  broken=true;await page.reload();await button("重试").waitFor();
  broken=false;await button("重试").click();await wait();
  assert.deepEqual(errors,[]);
  console.log("system-risk ok",report.version);
}finally{await browser.close();}
