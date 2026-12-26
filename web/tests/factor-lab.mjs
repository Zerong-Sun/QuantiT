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
  await root.getByRole("heading",{name:"因子研究室"}).waitFor();
  const liveCatalog = await page.evaluate(async()=>{
    const response = await fetch("/api/v1/factor-lab");
    if (!response.ok) return false;
    const data = await response.json();
    return Array.isArray(data.strategies) && data.strategies.length>0;
  });
  const checkNarrow = async()=>assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth));
  if (liveCatalog) {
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
  await click(/^重点跟踪/);
  const cards = root.locator(".fl-focus-cards button");
  if (process.env.QUANTIT_REQUIRE_FOCUS==="1") assert.equal(await cards.count(),3);
  if (await cards.count()) {
    for (const card of await cards.all()) {
      await card.click();
      assert.equal(await card.getAttribute("aria-pressed"),"true");
      await root.getByText(/影子研究目标/).waitFor();
      if (process.env.QUANTIT_REQUIRE_NEXT==="1") {
        await root.getByText("扩展研究",{exact:true}).waitFor();
        const meter=root.getByLabel("已核实月度换仓");
        assert.equal(await meter.getAttribute("max"),"12");
        assert.ok(Number(await meter.getAttribute("value"))>=0);
      }
      const variants = root.locator(".fl-variants button");
      assert.ok(await variants.count()>0);
      for (const variant of await variants.all()) {
        await variant.click();
        await chart.waitFor();
        assert.equal(await variant.getAttribute("aria-pressed"),"true");
        assert.equal(await root.locator(".fl-focus-columns h2").innerText(),await variant.innerText());
      }
      for (const name of ["行业偏离","行业贡献","个股贡献"]) {
        await click(name);
        assert.ok(await root.locator(".fl-attribution b").count()>0);
      }
      assert.ok(await root.locator(".fl-picks span").count()>0);
      await checkNarrow();
    }
    console.log("实际重点跟踪快照",await cards.count(),"项");
  } else {
    await root.getByText(/暂无重点跟踪快照/).waitFor();
  }
  } else {
    console.log("本机没有因子研究室快照，跳过实盘目录交互，改用夹具核对对比视图");
  }

  // Exercise all focus controls even on a fresh installation without local research results.
  const variant = {
    id:"original",name:"原方案",annual:.12,base:.08,stress:.1,stressBase:.07,
    drawdown:-.11,vol:.2,tracking:.06,turnover:.45,trimmed:-.03,lower:-.04,upper:.09,
    series:[{date:"2026-01",net:.01,base:.005,stress:.009,stressBase:.004,turnover:.15}],
  };
  const item = {
    id:"example",name:"样例策略",venue:"hk",months:1,forwardMonths:0,asof:"2026-02-01",
    recordedAt:"2026-02-02T00:00:00Z",earliestTrade:"2026-02-03",advice:"测试用",
    variants:[variant,{...variant,id:"alt",name:"行业配平",trimmed:.02}],
    sectors:[{name:"金融",base:.1,weight:.08,contribution:-.004}],
    contributors:[{symbol:"SAMPLE",contribution:.007}],holdings:[{symbol:"TARGET",weight:.075}],
  };
  const feed = {strategies:[],projects:[],factors:[],notes:[]};
  const pattern = "**/api/v1/factor-lab";
  await page.route(pattern,route=>route.fulfill({json:{...feed,focus:{notes:["测例"],items:[item,
    {...item,id:"empty",name:"等待回放",variants:[],holdings:[],forwardMonths:1}]}}}));
  await page.reload();
  await click(/^重点跟踪/);
  const cards = root.locator(".fl-focus-cards button");
  await root.getByText(/尚无完整前瞻月份/).waitFor();
  assert.match(await root.locator(".fl-robustness").innerText(),/-3.00 个百分点/);
  assert.match(await root.locator(".fl-robustness").innerText(),/-4.00% 至 9.00%/);
  assert.match(await root.locator(".fl-picks").innerText(),/TARGET\s+7.50%/);
  assert.match(await root.locator(".fl-attribution").innerText(),/-2.00/);
  await click("行业贡献");
  assert.match(await root.locator(".fl-attribution").innerText(),/-0.40/);
  await click("个股贡献");
  assert.match(await root.locator(".fl-attribution").innerText(),/SAMPLE\s+\+0.70/);
  await click("行业配平");
  assert.match(await root.locator(".fl-robustness").innerText(),/\+2.00 个百分点/);
  await root.getByRole("heading",{name:"风险归因 · 原方案"}).waitFor();
  await click("回撤");
  await chart.waitFor();
  await checkNarrow();
  await cards.nth(1).click();
  await root.getByText("暂无历史对照方案。").waitFor();
  assert.equal(await chart.count(),0);
  await page.unroute(pattern);
  await page.route(pattern,route=>route.fulfill({json:feed}));
  await page.reload();
  await click(/^重点跟踪/);
  await root.getByText(/暂无重点跟踪快照/).waitFor();
  await page.unroute(pattern);

  const compareFeed = {
    notes:[], projects:[],
    factors:[
      {id:"mom",name:"动量",description:"样例",advice:"",group:"价格",formula:"r12",source:"fixture",
        markets:[{venue:"us",n:40,asof:"2026-11",ic:0.04,unit:"原值",series:[{date:"2026-11",value:1.2}],top:[]}]},
      {id:"val",name:"价值",description:"样例",advice:"",group:"估值",formula:"bp",source:"fixture",
        markets:[{venue:"us",n:40,asof:"2026-11",ic:0.02,unit:"原值",series:[{date:"2026-11",value:0.8}],top:[]},
          {venue:"hk",n:30,asof:"2026-11",ic:0.01,unit:"原值",series:[{date:"2026-11",value:0.7}],top:[]}]},
    ],
    strategies:[
      {id:"alpha",name:"高收益样例",description:"回放",advice:"",source:"fixture",venue:"us",
        series:[{date:"2026-01",net:0.10,base:0.02,stress:0.09,stressBase:0.02,turnover:0.2},
          {date:"2026-02",net:0.05,base:0.01,stress:0.04,stressBase:0.01,turnover:0.1}]},
      {id:"beta",name:"低收益样例",description:"回放",advice:"",source:"fixture",venue:"us",
        series:[{date:"2026-01",net:-0.04,base:0.02,stress:-0.05,stressBase:0.02,turnover:0.2},
          {date:"2026-02",net:0.01,base:0.01,stress:0.00,stressBase:0.01,turnover:0.1}]},
    ],
  };
  await page.route(pattern,route=>route.fulfill({json:compareFeed}));
  await page.reload();
  await click(/^策略对比/);
  await root.getByLabel("研究排序").selectOption("return");
  assert.match(await root.locator(".fl-list button").first().innerText(), /高收益样例/);
  await root.getByLabel("研究排序").selectOption("drawdown");
  assert.match(await root.locator(".fl-list button").first().innerText(), /高收益样例/);
  await root.getByLabel("对比 高收益样例").check();
  await root.getByLabel("对比 低收益样例").check();
  await click("对比视图");
  await root.getByRole("region",{name:"策略对照表"}).waitFor();
  await root.getByRole("region",{name:"策略收益差矩阵"}).waitFor();
  assert.match(await root.locator(".fl-compare").innerText(), /高收益样例/);
  await click(/^因子库/);
  await root.getByLabel("对比 动量").check();
  await root.getByLabel("对比 价值").check();
  await click("对比视图");
  await root.getByRole("region",{name:"因子市场 IC 矩阵"}).waitFor();
  assert.match(await root.locator(".fl-compare").innerText(), /0\.04/);
  await page.unroute(pattern);
  assert.deepEqual(errors,[]);
  console.log("因子研究室验收通过");
} finally {
  await browser.close();
}
