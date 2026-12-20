// Read-only against the local workbench. SP_FIXTURE=1 also works while the paper API is offline.
import assert from "node:assert/strict";
import { chromium } from "playwright-core";

const baseURL = process.env.QUANTIT_URL ?? "http://127.0.0.1:8000";
const endpoint = "/api/v1/strategy-paper";
const browser = await chromium.launch(process.env.CHROME_PATH
  ? { executablePath: process.env.CHROME_PATH } : { channel: "chrome" });

async function fixtures(request) {
  const books = [];
  for (const kind of ["equity", "futures"]) {
    const lab = await (await request.get("/api/v1/strategy-lab/" + kind)).json();
    for (const [key, m] of Object.entries(lab.models)) {
      books.push({
        id: kind + "-v1-" + key, title: m.title, kind, generation: 1, description: "历史记录与模拟账户分别计量。",
        status: "仅研究", created: "", asof: null, capital: 0, cash: 0, equity: 0,
        nav: [], trades: [], positions: [], pending: [], next: null,
        history: { ...m.metrics, series: m.series, benchmark: kind === "equity" ? "同池等权" : "零息现金",
          validation: m.validation.annual, note: "测试用历史复核样本。" },
      });
    }
    const equity = kind === "equity";
    books.push({
      ...books[books.length-1], id: kind + "-v2-example", title: equity ? "测试 · 轮动" : "测试 · 风险控制", generation: 2,
      status: equity ? "等待开盘" : "持仓中", created: "2026-01-01", asof: equity ? null : "2026-01-03",
      next: "2026-01-05", capital: 100000, cash: equity ? 100000 : 100012, equity: equity ? 100000 : 100012,
      nav: equity ? [{date: "2026-01-01", equity: 100000}]
        : [{date: "2026-01-01", equity: 100000}, {date: "2026-01-03", equity: 100012}],
      pending: equity ? [{symbol:"AAA",weight:0.25},{symbol:"BBB",weight:0.75}] : [{symbol:"VX", quantity:0}],
      trades: equity ? [] : [{date:"2026-01-03",symbol:"VX",quantity:1,side:"sell",price:21.0365,fees:53}],
      positions: equity ? [] : [{symbol:"VX",quantity:-1,price:20.9715}],
    });
  }
  return {books, updated:"2026-01-03T12:00:00+08:00", warnings:[]};
}

try {
  const page = await browser.newPage({baseURL, viewport:{width:1440,height:1020}});
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  const sample = await fixtures(page.request);
  const source = process.env.SP_FIXTURE ? sample : await (await page.request.get(endpoint)).json();
  assert.ok(source.books.length >= 6);
  let stub = process.env.SP_FIXTURE ? sample : undefined;
  let failed = false;
  await page.route("**/api/**", route => {
    const request = route.request();
    if (request.method() !== "GET") {
      errors.push(request.method() + " " + request.url());
      return route.abort();
    }
    if (request.url().endsWith(endpoint)) {
      if (failed) return route.fulfill({status:503,json:{detail:"测试中断"}});
      if (stub) return route.fulfill({json:stub});
    }
    return route.continue();
  });
  const title = page.locator(".sp-main article h2");
  const forward = page.getByRole("region",{name:"前瞻模拟"});
  const chart = page.getByRole("region",{name:"历史复核"});
  const select = page.getByLabel("切换策略");
  const waitForBook = async b => {
    await page.getByRole("heading",{name:b.title,exact:true}).waitFor();
    assert.equal(await forward.count(), b.created ? 1 : 0);
    assert.equal(await chart.locator("dd").first().innerText(), (100 * b.history.annual).toFixed(2)+"%");
    const slider = chart.getByRole("slider");
    await slider.press("Home");
    assert.equal(await slider.getAttribute("aria-valuenow"),"0");
    await slider.press("End");
    assert.equal(await slider.getAttribute("aria-valuenow"),String(b.history.series.length-1));
    await chart.getByRole("button",{name:"回撤",exact:true}).click();
    assert.match(await slider.getAttribute("aria-valuetext"), /回撤.*%/);
    await chart.getByRole("button",{name:"双倍成本"}).click();
    assert.match(await slider.getAttribute("aria-valuetext"), /双倍成本/);
    await chart.getByRole("button",{name:"净值"}).click();
    const check = page.locator(".sp-refit");
    if (b.refit) {
      await check.locator("summary").click();
      assert.equal(await check.locator("tbody tr").count(), b.refit.years.length);
      assert.equal(await check.locator("dd").first().innerText(), (100 * b.refit.annual).toFixed(2)+"%");
      await check.locator("summary").click();
    } else {
      assert.equal(await check.count(), 0);
    }
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth));
  };
  assert.ok((await page.goto("/strategy-paper")).ok());
  await title.waitFor();
  assert.equal(await page.getByRole("button",{name:"策略模拟",exact:true}).getAttribute("aria-current"),"page");
  assert.equal(await page.locator(".sp-list button").count(),source.books.length);
  for (const b of source.books) {
    await page.locator(`.sp-list button[data-book="${b.id}"]`).click();
    await waitForBook(b);
    assert.equal(new URL(page.url()).searchParams.get("book"),b.id);
  }
  for (const width of [1440,390]) {
    await page.setViewportSize({width,height:1020});
    for (const kind of ["equity","futures"]) {
      const book = source.books.find(b=>b.kind===kind && b.created && b.generation===2) ??
        source.books.find(b=>b.kind===kind && b.created) ?? source.books.find(b=>b.kind===kind);
      await page.goto("/strategy-paper?book="+encodeURIComponent(book.id));
      await waitForBook(book);
      await page.evaluate(()=>window.scrollTo(0,0));
      if (process.env.SP_SCREENSHOTS) await page.screenshot({path:process.env.SP_SCREENSHOTS+"/"+kind+width+".png",fullPage:true});
      if (width===390) {
        await select.selectOption(source.books[0].id);
        await page.getByRole("heading",{name:source.books[0].title,exact:true}).waitFor();
      }
    }
  }
  for (const [path,id] of [["/equity-lab","equity-v1-macro"],["/futures","futures-v1-macro"]]) {
    await page.goto(path);
    await page.locator(".sl .fl-segment button").last().click();
    await page.getByText("查看策略模拟 →").click();
    await title.waitFor();
    assert.equal(await select.inputValue(),id);
  }
  stub = {...sample,warnings:["测试用行情延迟"]};
  await page.goto("/strategy-paper?book=equity-v2-example");
  await page.getByText("测试用行情延迟").waitFor();
  await forward.getByText(/仅一个记录点/).waitFor();
  assert.equal(await forward.getByRole("slider").count(),0);
  await forward.getByRole("button",{name:"待执行 2"}).click();
  await page.getByRole("searchbox").fill("bbb");
  assert.equal(await page.locator(".sp-ledger tbody tr").count(),1);
  await page.getByText("75.00%").waitFor();
  await select.selectOption("futures-v2-example");
  await forward.getByRole("slider").waitFor();
  assert.ok(await forward.locator("svg > text").evaluateAll(labels => {
    const [a,b] = labels.map(el => el.getBoundingClientRect());
    return a.right + 2 <= b.left;
  }));
  await page.getByText("当前持仓 · 1").click();
  await page.getByText("模拟成交 · 1").click();
  await page.locator(".sp-ledger").getByText("卖出").waitFor();
  await page.getByText("-1",{exact:true}).waitFor();
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth));
  failed = true;
  await page.getByText("刷新账本").click();
  await page.getByText(/当前保留上次读取的结果/).waitFor();
  assert.equal(await title.innerText(),"测试 · 风险控制");
  failed = false;
  await page.getByText("重试").click();
  await page.getByText("刷新账本").waitFor();
  assert.deepEqual(errors,[]);
  console.log("Strategy paper passed:",source.books.length,"books, chart controls, mobile, links, ledger, retry.");
} finally { await browser.close(); }
