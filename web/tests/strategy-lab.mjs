// Requires the two locally generated strategy snapshots. Never write to paper accounts.
import assert from "node:assert/strict";
import { chromium } from "playwright-core";

const baseURL = process.env.QUANTIT_URL ?? "http://127.0.0.1:8000";
const browser = await chromium.launch(process.env.CHROME_PATH
  ? { executablePath: process.env.CHROME_PATH } : { channel: "chrome" });
try {
  const page = await browser.newPage({baseURL, viewport:{width:1440,height:950}});
  const errors = [];
  page.on("pageerror", e=>errors.push(e.message));
  await page.route("**/api/**", route=>{
    if(route.request().method()==="GET") return route.continue();
    errors.push(route.request().method()+" "+route.request().url());
    return route.abort();
  });
  for (const [kind, route, label] of [["equity","/equity-lab","美股策略验证"],["futures","/futures","美国期货"]]) {
    const url="/api/v1/strategy-lab/"+kind;
    const data=await (await page.request.get(url)).json();
    const baseline=data.models[data.winner];
    const csv=await (await page.request.get(url+"?format=csv")).text();
    assert.equal(csv.trim().split("\n").length,1+Object.keys(data.models).length*(baseline.metrics.n+baseline.validation.n));
    assert.ok((await page.goto(route)).ok());
    await page.locator(".sl h1").waitFor();
    assert.equal(await page.getByRole("button",{name:label,exact:true}).getAttribute("aria-current"),"page");
    for (const size of [1440,390]) {
      await page.setViewportSize({width:size,height:960});
      const buttons=page.locator(".sl .fl-segment button");
      for (let i=0; i<3;i++) {
        await buttons.nth(i).click();
        assert.equal(await buttons.nth(i).getAttribute("aria-pressed"),"true");
        const model=Object.values(data.models)[i];
        assert.equal(await page.locator(".sl dd").first().innerText(),(model.metrics.annual*100).toFixed(2)+"%");
        const checkbox=page.getByRole("checkbox",{name:"曲线按双倍成本"});
        await checkbox.check();
        const slider=page.getByRole("slider");
        await slider.press("Home");
        assert.equal(await slider.getAttribute("aria-valuenow"),"0");
        await slider.press("End");
        assert.equal(await slider.getAttribute("aria-valuenow"),String(model.metrics.n));
        await checkbox.uncheck();
      }
      await buttons.first().click();
      if (kind==="equity") {
        await page.getByRole("searchbox").fill("NO_MATCH_!");
        await page.getByText("组合中没有匹配项。").waitFor();
        await page.getByRole("searchbox").clear();
      } else {
        assert.equal(await page.locator(".sl-curve strong").count(),3);
      }
      await page.evaluate(()=>window.scrollTo(0,0));
      if (process.env.SL_SCREENSHOTS) await page.screenshot({path:process.env.SL_SCREENSHOTS+"/"+kind+size+".png"});
      for (const el of await page.locator(".sl details summary").all()) await el.click();
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      await page.reload();
      await page.locator(".sl h1").waitFor();
    }
    console.log(kind,data.version,"ok");
  }
  await page.route("**/api/v1/strategy-lab/equity", route=>route.fulfill({status:503,json:{detail:"缺少数据"}}), {times:1});
  await page.getByRole("button",{name:"美股策略验证"}).click();
  await page.getByRole("button",{name:"重试"}).click();
  await page.locator(".sl h1").waitFor();
  assert.deepEqual(errors,[]);
} finally { await browser.close(); }
