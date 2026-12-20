import { useEffect, useState } from "react";
import { Plot } from "./FactorLab";
import "./strategyLab.css";

type Kind = "equity" | "futures";
type Stats = { total:number; annual:number; drawdown:number; n:number; worst:number };
type Metrics = Stats & { base:number; stress:number; stressBase:number; low:number; high:number; trimmed:number;
  start:string; end:string; worstDate:string; turnover:number };
type Term = {term:string; value:number};
type Pick = {symbol:string; sector:string; score:number; weight:number; terms:Term[]};
type Trade = {entry:string; exit:string; contract:string; position:number; turnover:number; grossUSD:number; feesUSD:number};
type Model = {
  title:string; validation:Stats & {score:number; base:number}; metrics:Metrics;
  alternative?:{swaps:number; held:number; annual:number; base:number};
  years:{year:number; n:number; net:number; base:number; stress:number}[];
  regimes:{label:string; n:number; net:number; base:number; active:number}[];
  series:{date:string; nav:number; base:number; stress:number}[];
  signal:{date:string; position:number; prediction:number|null; terms:Term[]; holdings:Pick[]; count:number; entry:string};
  exposure:number; cost:number; trades:Trade[]; sectors:{name:string; active:number}[];
};
type Report = {
  kind:Kind; version:string; winner:string; models:Record<string,Model>; built:string;
  train:{start:string; through:string; samples:number; periods:number};
  curve:{date:string; days:number; carry:number; legs:{contract:string; settle:number}[]};
  source:{contracts:number; sessions:number; rolls:number; start:string; end:string; symbols:number; rows:number;
          months:number; coverage:number; cash_exits:number; min_stocks:number; max_stocks:number};
  factors:{name:string; key:string; train:number; test:number; coef:number}[];
  cooling:(Metrics & {entries:number; unfiltered:Stats; early:boolean})[];
  passive:Stats; history:Metrics; spread:{summary:string; rules:string; metrics:{drawdown:number; fees:number}};
  context:Record<string,number>; labels:Record<string,string>; events:{date:string; change:number; upper:number}[];
  sources:{source:string; rows:number; url:string; through:string; lag_days:number}[];
};
const pct = (v:number) => (100*v).toFixed(2)+"%";
const pp = (v:number) => (100*v).toFixed(2)+" 个百分点";
const money = (v:number) => v.toLocaleString("zh-CN",{maximumFractionDigits:2});
const endpoint = (kind:Kind) => "/api/v1/strategy-lab/"+kind;

function Decisions({r,m}:{r:Report; m:Model}) {
  const [query,setQuery] = useState("");
  const s = m.signal;
  if (r.kind === "futures") return <>
    <div className="sl-curve">{r.curve.legs.map((leg,i)=><div key={leg.contract}>
      <span>{["近月","次月","远月"][i]} · {leg.contract}</span><strong>{leg.settle.toFixed(4)}</strong>
    </div>)}</div>
    <p>按距到期超过 7 日选取合约。{s.date} 次月升水 {pct(r.curve.carry)}，{r.curve.carry>.02?"高于":"未超过"} 2% 门槛。
      {s.prediction!==null && <>模型预测未来五期累计点差占信号日结算价 {pct(s.prediction)}。</>}
      规则输出为<strong>{s.position===-1?"空一张":"空仓"}</strong>，仅作历史复算。</p>
    {s.terms.length>0 && <p>主要预测贡献为 {s.terms.map(t=>t.term+" "+pct(t.value)).join("、")}。</p>}
    <details><summary>查看换仓日和最差日 · 共 {m.metrics.turnover} 张次，费用 {money(m.cost)} 美元</summary>
      <p>费用按换仓张次计算，毛损益按换仓后至下次结算的持仓计算。末笔含期末平仓费。所有交易日见账本。</p>
      <div className="sl-scroll"><table><thead><tr><th>入场结算</th><th>到期日</th><th>仓位</th><th>张次</th><th>毛损益 $</th><th>费用 $</th></tr></thead>
        <tbody>{[...m.trades].reverse().map(t=><tr key={t.entry}><td>{t.entry}</td><td>{t.contract}</td><td>{t.position}</td><td>{t.turnover}</td><td>{money(t.grossUSD)}</td><td>{t.feesUSD}</td></tr>)}</tbody></table></div>
    </details>
  </>;
  const matches = s.holdings.filter(h=>(h.symbol+" "+h.sector).toLowerCase().includes(query.trim().toLowerCase()));
  return <>
    <p>{s.date} 收盘截面共 {s.count} 只，按分数选出前 {s.holdings.length} 只。对应首开日 {s.entry}，该月尚未计入验证收益。排名和分数仅在同一截面内可比。</p>
    <label>筛选目标组合 <input type="search" placeholder="代码或行业" value={query} onChange={e=>setQuery(e.target.value)}/></label>
    <div className="sl-scroll"><table><thead><tr><th>代码</th><th>行业</th><th>权重</th><th>分数</th><th>主要分数贡献</th></tr></thead>
      <tbody>{matches.map(h=><tr key={h.symbol}><td>{h.symbol}</td><td>{h.sector}</td><td>{pct(h.weight)}</td><td>{h.score.toFixed(3)}</td>
        <td>{h.terms.map(t=>t.term+" "+t.value.toFixed(3)).join("、")}</td></tr>)}</tbody></table></div>
    {!matches.length && <p role="status">组合中没有匹配项。</p>}
    <details><summary>行业归因</summary>
      <p>各期主动权重乘股票毛收益后相加，不含费用和复利。按静态行业归类，仅作解释。</p>
      {m.sectors.map(t=><div className="sl-line" key={t.name}><span>{t.name}</span><b>{pp(t.active)}</b></div>)}
    </details>
  </>;
}

function Study({r}:{r:Report}) {
  const [model,setModel] = useState(r.winner);
  const [stress,setStress] = useState(false);
  const m = r.models[model], a = m.metrics, f = r.kind==="futures", unit = f?"期":"月";
  const base = f?"现金（零息）":"同池等权";
  const pass = a.annual>0 && a.annual>a.base && a.stress>0;
  const candidate = r.models[r.winner];
  const delta = r.models.macro.metrics.annual - r.models[f?"price":"micro"].metrics.annual;
  const source=r.source;
  return <main className="overview-page factor-lab sl">
    <header className="page-heading">
      <div><p className="eyebrow">策略研究　/　冻结复核</p><h1>{f?"美国期货 · VIX 月合约":"美股策略验证 · 月度选股"}</h1>
        <p>2020–2023 年验证选出「{candidate.title}」。{a.start} 至 {a.end} 模拟复核，未连接券商。</p></div>
      <div className="fl-flex">
        {!f && <a href="/equity-risk">美股仓位与风险回放 →</a>}
        <a href={"/strategy-paper?book="+encodeURIComponent(r.kind+"-v1-"+model)}>查看策略模拟 →</a>
        <a className="sl-download" href={endpoint(r.kind)+"?format=csv"}>下载逐期账本 ↓</a>
      </div>
    </header>
    <div className="sl-layout">
      <section className="fl-detail">
        <div className="fl-flex"><h2>复核净值</h2>
          <label><input type="checkbox" checked={stress} onChange={e=>setStress(e.target.checked)}/>曲线按双倍成本</label></div>
        <div className="fl-segment">{Object.entries(r.models).map(([key,item])=>
          <button key={key} aria-pressed={key===model} onClick={()=>setModel(key)}>{item.title}{key===r.winner?" · 入选":""}</button>)}</div>
        <dl className="fl-stats">
          <div><dt>扣费年化</dt><dd>{pct(a.annual)}</dd></div><div><dt>基准年化</dt><dd>{pct(a.base)}</dd></div>
          <div><dt>最大回撤</dt><dd>{pct(a.drawdown)}</dd></div><div><dt>双倍成本年化</dt><dd>{pct(a.stress)}</dd></div>
        </dl>
        <Plot key={model} title={stress?"双倍成本":"策略"} reference={base} format={v=>v.toFixed(3)}
          data={m.series.map(p=>({date:p.date,v:stress?p.stress:p.nav,b:p.base}))}/>
        <p className="fl-caption">{a.n} {unit}，初始净值为 1。{stress?"压力曲线仅加倍策略成本，基准仍按原成本。":""}最差单{unit}在 {a.worstDate} 结束，收益 {pct(a.worst)}。</p>
      </section>
      <aside className="fl-detail sl-side">
        <div className="fl-flex"><h2>策略规则</h2><span className={pass?"fl-tag":"sl-warn"}>{pass?"仅通过初筛":"未通过初筛"}</span></div>
        <h3>{m.title} · {model===r.winner?"验证期入选":"对照实验"}</h3>
        {f?<><p>收盘后判断次月结算价是否高出近月 2% 以上。{model!=="carry"?"同时要求岭回归预测未来五期点差为负。":""}成立时下一结算做空一张，失效时平仓。</p>
          <p>起始 10 万美元，乘数 1,000，每张每边 53 美元，换月平旧开新。持仓占 {pct(m.exposure)}，忽略保证金调整、利息和盘中强平。</p>
          <p>假设市场愿为波动率保险支付溢价。突发风险可令近月急涨，空头可能迅速亏损。</p></>:
          <><p>上月末取当时可见的标普成分，按{model==="momentum"?"跳过最近一个月的动量":"岭回归预测的下月收益排名"}选前 20% 等权。{model==="macro"?"九项宏观和风格状态与股票特征交互。":""}</p>
          <p>次月首开调仓，到下一月首开再平衡。按漂移后仓位计算双边换手，单边 10 基点，含首末建平仓。</p>
          <p>趋势延续和行业集中都可能推高收益。缺少部分历史退市股，不能代表完整标普 500。</p></>}
        <p className="sl-verdict">年化相差 {pp(a.annual-a.base)}。初筛要求净收益为正、跑赢{base}、双倍成本仍盈利。历史检验无法证明未来有效。</p>
      </aside>
    </div>
    <section className="fl-detail">
      <h2>选型与稳定性</h2>
      <p>验证得分为净年化减去一半回撤幅度。验证期基准年化 {pct(m.validation.base)}。每段从空仓开始，2024 年后不再换模型。加入宏观与风格后，较同类量价模型年化变化 {pp(delta)}。</p>
      <div className="sl-scroll"><table><thead><tr><th>候选</th><th>验证年化</th><th>验证得分</th><th>复核年化</th><th>复核回撤</th><th>双倍成本年化</th></tr></thead>
        <tbody>{Object.entries(r.models).map(([k,t])=><tr key={k} className={k===model?"sl-selected":""}><td>{t.title}{k===r.winner?" · 入选":""}</td>
          <td>{pct(t.validation.annual)}</td><td>{pct(t.validation.score)}</td><td>{pct(t.metrics.annual)}</td><td>{pct(t.metrics.drawdown)}</td><td>{pct(t.metrics.stress)}</td></tr>)}</tbody></table></div>
      <p className="sl-verdict">「{m.title}」剔除主动收益最高的三个{unit}后，年化差为 {pp(a.trimmed)}。主动收益算术年化均值的 95% 区间为 {pct(a.low)} 至 {pct(a.high)}。
        {a.low<=0 && a.high>=0?"区间跨零，尚不能确认稳定超额。":""}按 {f?"21 期":"6 个月"}循环区块重采样 3,000 次，未校正多次试验。</p>
      <div className="sl-pair"><div><h3>按入场年累计</h3>
        <div className="sl-scroll"><table><thead><tr><th>年份</th><th>{unit}数</th><th>净收益</th><th>基准</th><th>双倍成本</th></tr></thead>
          <tbody>{m.years.map(y=><tr key={y.year}><td>{y.year}</td><td>{y.n}</td><td>{pct(y.net)}</td><td>{pct(y.base)}</td><td>{pct(y.stress)}</td></tr>)}</tbody></table></div></div>
        <div><h3>政策利率近 63 期净变化 · 每{unit}均值</h3>
          <div className="sl-scroll"><table><thead><tr><th>环境</th><th>{unit}数</th><th>净收益</th><th>基准</th><th>主动收益</th></tr></thead>
            <tbody>{m.regimes.map(y=><tr key={y.label}><td>{y.label}</td><td>{y.n}</td><td>{pct(y.net)}</td><td>{pct(y.base)}</td><td>{pct(y.active)}</td></tr>)}</tbody></table></div></div></div>
      {!f && m.alternative && <p>将复核段中两源差异至少一个百分点的 {m.alternative.swaps} 条收益替换为新浪值，涉及 {m.alternative.held} 个持仓月。固定排名，策略年化变为 {pct(m.alternative.annual)}，同池等权为 {pct(m.alternative.base)}。未重新拟合或修正公司行动。</p>}
      {f && <><h3>持续做空与跨月价差</h3><p>同期始终空一张的年化为 {pct(r.passive.annual)}，最大回撤 {pct(r.passive.drawdown)}。单独升水规则在 {r.history.start} 至 {r.history.end} 年化为 {pct(r.history.annual)}。</p>
        <p>{r.spread.summary}复查最大回撤 {pct(-r.spread.metrics.drawdown)}，交易费用 {money(r.spread.metrics.fees)} 美元。{r.spread.rules}</p>
        <details><summary>追加探索 · 高位回落与持续做空的四段对照</summary>
          <p>超过此前 126 期结算价的 75% 分位且当日同合约下跌，下一结算空一张，持有五期。先固定规则，再取 2009–2012 年旧档作逆向留出。其余区间已见过，不能视为盲测。各段从 10 万美元重新开始。</p>
          <div className="sl-scroll"><table><thead><tr><th>区间</th><th>入场</th><th>回落年化</th><th>最大回撤</th><th>双倍成本年化</th><th>持续空头年化</th><th>持续空头回撤</th></tr></thead>
            <tbody>{r.cooling.map(row=><tr key={row.start}><td>{row.start} 至 {row.end}{row.early?" · 早期留出":""}</td>
              <td>{row.entries}</td><td>{pct(row.annual)}</td><td>{pct(row.drawdown)}</td><td>{pct(row.stress)}</td><td>{pct(row.unfiltered.annual)}</td><td>{pct(row.unfiltered.drawdown)}</td></tr>)}</tbody></table></div>
        </details></>}
    </section>
    <section className="fl-detail"><h2>{f?"期限结构与规则输出":"目标组合与入选理由"}</h2>
      <Decisions key={model} r={r} m={m}/></section>
    <section className="fl-detail"><h2>因子与数据核验</h2>
      <p>冻结版训练标签从 {r.train.start} 对应的信号起算，最晚在 {r.train.through} 成熟，共 {money(r.train.samples)} 行。{f?
        "按时间计算单因子与未来五期点差比例的秩相关，标签重叠。系数来自宏观模型。":
        "先按月计算因子与次期收益的秩相关，再跨月取均值。系数来自微观模型。"}系数反映模型权重，不代表因果关系。</p>
      <div className="sl-pair">
        <div className="sl-scroll"><table><thead><tr><th>因子</th><th>训练 IC</th><th>复核 IC</th><th>系数</th></tr></thead>
          <tbody>{r.factors.map(t=><tr key={t.key}><td>{t.name}</td><td>{t.train.toFixed(3)}</td><td>{t.test.toFixed(3)}</td><td>{t.coef.toFixed(4)}</td></tr>)}</tbody></table></div>
        <div><h3>信号日可用的宏观和风格数据 · {m.signal.date}</h3>
          <p className="fl-caption">日频延后 5 个自然日。五因子按最近三个月收益相加，延后 75 天。部分历史数据可能修订。</p>
          {Object.entries(r.context).map(([k,v])=><div key={k} className="sl-line"><span>{r.labels[k]}</span><b>{v.toFixed(2)}{k==="vix"?"":k==="policy"||k==="slope"||k==="shock"?" 个百分点":"%"}</b></div>)}</div>
      </div>
      <details><summary>美联储目标利率调整记录</summary>{r.events.map(e=><div key={e.date} className="sl-line"><span>{e.date}</span><b>{Math.round(e.change*100)} 基点 · 上限 {e.upper}%</b></div>)}</details>
      <details><summary>来源、覆盖与复算</summary>
        <p>{f?<><a href="https://www.cboe.com/markets/us/futures/market-statistics/historical-data/futures">Cboe 月合约</a> · {source.contracts} 张合约，{source.sessions} 个结算日，{source.rolls} 次换月。同一合约逐日计价，结算价成交是模拟假设。</>:
          <>历史成分与复权行情交集共 {source.symbols} 只、{source.months} 个月、{money(source.rows)} 个证券月。覆盖 {pct(source.coverage)}，每月 {source.min_stocks}–{source.max_stocks} 只，含 {source.cash_exits} 笔现金退出。早期缺失更多，股票池有幸存偏差。</>}</p>
        {r.sources.map(t=><div className="sl-line" key={t.source}><a href={t.url}>{t.source}</a><span>{money(t.rows)} 行 · 截至 {t.through} · 延后 {t.lag_days} 天</span></div>)}
        <p><code>.venv311/bin/python -m scripts.strategy_lab --market {r.kind}</code></p>
        <a href={endpoint(r.kind)} download={r.kind+".json"}>下载研究快照</a> · 版本 {r.version} · 生成于 {new Date(r.built).toLocaleString("zh-CN")}
      </details>
    </section>
  </main>;
}

export function StrategyLab({kind}:{kind:Kind}) {
  const [report,setReport] = useState<Report>();
  const [error,setError] = useState("");
  const [attempt,setAttempt] = useState(0);
  useEffect(()=>{
    const controller = new AbortController();
    setError("");
    fetch(endpoint(kind),{signal:controller.signal}).then(async response=>{
      const data = await response.json();
      if (!response.ok || data.kind!==kind || !data.models?.[data.winner]) throw Error(data.detail || "快照格式错误");
      if (!controller.signal.aborted) setReport(data);
    }).catch(e=>{if (!controller.signal.aborted) setError(String(e));});
    return ()=>controller.abort();
  },[attempt,kind]);
  if (report) return <Study r={report}/>;
  return <main className="overview-page">{error?<div role="alert">{error} <button onClick={()=>setAttempt(attempt+1)}>重试</button>
    <p>准备本地研究数据后执行 <code>.venv311/bin/python -m scripts.strategy_lab --market {kind}</code></p></div>:"正在读取本机研究快照…"}</main>;
}
