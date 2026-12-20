import { useEffect, useMemo, useRef, useState, type PointerEvent } from "react";
import { assertJsonResponse } from "../jsonResponse";
import "./equityRisk.css";

const endpoint = "/api/v1/equity-risk";
const periods = { validation: "验证期", test: "复核期" };
type Period = keyof typeof periods;
type Point = {
  date: string; signal: string; nav: number; drawdown: number; exposure: number; target: number;
  vol20: number; vix: number; forecast: number;
};
type Metric = {
  annual: number; drawdown: number; volatility: number; exposure: number; turnover: number; trades: number;
  stressAnnual: number; delayAnnual: number; delayDrawdown: number; beta: number; matchedAnnual: number;
  matchedDrawdown: number; worstDay: number; worstGap: number; stressDrawdown: number;
  timingInterval: [number,number]; peak: string; trough: string; recovery: string | null;
};
type Episode = {
  year: number; peak: string; trough: string; end: string;
  models: Record<string, {
    loss: number; rebound: number; exposure: number; reboundExposure: number; halfDate: string | null;
  }>;
};
type Stage = {
  start: string; end: string; months: number; equalAnnual: number;
  metrics: Record<string, Metric>; daily: Record<string, Point[]>; events: Episode[];
};
type Snapshot = {
  version: string; winner: string;
  models: Record<string, { name: string; rule: string; candidate: boolean }>;
  gates: { label: string; pass: boolean; detail: string }[]; passed: boolean; notes: string[];
  stages: Record<Period, Stage>;
};

const pct = (x: number, digits=2) => (x*100).toFixed(digits)+"%";
const gap = (x: number) => Math.abs(x)<.00005 ? "相差不足 0.01 个百分点" :
  (x>0 ? "高 " : "低 ")+(Math.abs(x)*100).toFixed(2)+" 个百分点";
function checked(data: Snapshot) {
  const invalid = new Error("仓位研究快照不完整，或不同方案的交易日期不一致。");
  if (!data?.version || !data.models?.[data.winner]?.candidate || !data.models.full || !data.models.fixed ||
    !Array.isArray(data.gates) || !data.gates.length || !data.gates.every(g => g?.label && typeof g.pass==="boolean") ||
    data.passed !== data.gates.every(g=>g.pass) || !Array.isArray(data.notes) || !data.stages) throw invalid;
  for (const s of [data.stages.validation, data.stages.test]) {
    const dates = s?.daily?.full;
    if (!Array.isArray(dates) || dates.length<2 || dates[0]?.date!==s.start || !Array.isArray(s.events) ||
      dates[dates.length-1]?.date!==s.end || !Number.isFinite(s.equalAnnual)) throw invalid;
    for (const [key,model] of Object.entries(data.models)) {
      const m = s.metrics?.[key], rows = s.daily[key];
      if (!model?.name || !model.rule || !m?.trough || ![m.annual, m.drawdown, m.volatility, m.exposure,
        m.turnover, m.trades, m.stressAnnual, m.delayAnnual, m.delayDrawdown, m.beta, m.matchedAnnual,
        m.matchedDrawdown, m.worstDay, m.worstGap, m.stressDrawdown, m.timingInterval?.[0],
        m.timingInterval?.[1]].every(Number.isFinite) || !Array.isArray(rows) || rows.length!==dates.length ||
        !s.events.every(e => e?.peak<e.trough && e.trough<e.end &&
          [e.peak,e.trough,e.end].every(date => dates.some(p=>p?.date===date)) &&
          [e.models?.[key]?.loss,e.models?.[key]?.rebound,e.models?.[key]?.exposure,
            e.models?.[key]?.reboundExposure].every(Number.isFinite)) ||
        !rows.every((p,i) => p?.date && p.date===dates[i]?.date && (!i || rows[i-1].date<p.date)
          && p.signal && p.signal<p.date && p.nav>0 && [p.nav,p.exposure,p.target,p.drawdown,p.vol20,p.vix,p.forecast].every(Number.isFinite))) {
        throw invalid;
      }
    }
  }
  return data;
}

const bands = {exposure:"股票仓位", nav:"扣费净值", drawdown:"日度回撤"};
type Field = keyof typeof bands;
const value = (key: Field, x: number) => key==="nav" ? x.toFixed(3) : pct(x);
type Line = { key: string; rows: Point[]; label: string; tone: string };

function Band({lines, field, cursor}: {lines: Line[]; field: Field; cursor: number}) {
  const {paths, top, bottom, y} = useMemo(() => {
    const values = lines.flatMap(l => l.rows.map(p => p[field]));
    const top = field==="exposure" ? 1 : field==="drawdown" ? 0 : Math.ceil(Math.max(...values)*10)/10;
    const bottom = field==="exposure" ? 0 : field==="drawdown" ? Math.floor(Math.min(-.05,...values)*20)/20 :
      Math.floor(Math.min(top-.01,...values)*10)/10;
    const y = (n: number) => 100*(top-n)/(top-bottom);
    const paths = lines.map(line => line.rows.map((p,i) =>
      (i ? "L" : "M")+(1000*i/(line.rows.length-1)).toFixed(2)+","+y(p[field]).toFixed(2)).join(""));
    return {paths, top, bottom, y};
  }, [lines,field]);
  const axis = (x: number) => field==="nav" ? x.toFixed(2) : pct(x,0);
  return <div className="er-band">
    <div className="er-band-head"><b>{bands[field]}</b> {value(field,lines[0].rows[cursor][field])}</div>
    <div className="er-axis"><span>{axis(top)}</span><span>{axis(bottom)}</span></div>
    <div className="er-lines">
      <svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true">
        {lines.map((l,i) => <path key={l.key} d={paths[i]} className={l.tone}
          fill="none" stroke="currentColor" strokeWidth={i ? 1.4 : 2} vectorEffect="non-scaling-stroke"/>).reverse()}
      </svg>
      <i className="er-dot" style={{top:y(lines[0].rows[cursor][field])+"%",left:100*cursor/(lines[0].rows.length-1)+"%"}}/>
    </div>
  </div>;
}

function EpisodeTable({event,lines,jump}: {event: Episode; lines: Line[]; jump:(day:string)=>void}) {
  const fields = {loss:"跌段收益",exposure:"跌段平均仓位",rebound:"谷后收益",reboundExposure:"谷后平均仓位"};
  return <div className="er-episode">
    <h3>{event.year} 年满仓组合最大回撤区间与谷后 20 个交易日</h3>
    <div className="er-jumps">{([["前高",event.peak],["谷底",event.trough],["谷后第 20 日",event.end]] as const)
      .map(([label,date])=><button key={label} onClick={()=>jump(date)}>{label} <b>{date}</b></button>)}</div>
    <table className="er-matrix" aria-label="压力区间对比">
      <thead><tr><th>方案</th>{Object.values(fields).map(label=><th key={label}>{label}</th>)}<th>跌段首次仓位 ≤ 50%</th></tr></thead>
      <tbody>{lines.map(l=>{
        const row = event.models[l.key], first = row.halfDate;
        return <tr key={l.key}><td className={l.tone}>{l.label}</td>
          {(Object.keys(fields) as (keyof typeof fields)[]).map(k=><td key={k} data-col={fields[k]}>{pct(row[k])}</td>)}
          <td data-col="跌段首次仓位 ≤ 50%">{first ? <button onClick={()=>jump(first)}>{first}</button> : "未触及"}</td>
        </tr>;
      })}</tbody>
    </table>
    <p className="fl-caption">同一时间段比较各方案，区间收益按起止日净值计算，仓位从起始日的下一交易日算起。</p>
  </div>;
}

function Replay({stage:s,model,report}: {stage: Stage; model: string; report: Snapshot}) {
  const [event,zoom] = useState<Episode>();
  const dates = s.daily.full;
  const first = event ? dates.findIndex(p=>p.date===event.peak) : 0;
  const end = event ? dates.findIndex(p=>p.date===event.end) : dates.length-1;
  const lines = useMemo(() => [...new Set([model,"full","fixed"])].map((key,i) => ({
    key, label:report.models[key].name, rows:s.daily[key].slice(first,end+1),
    tone:i===0 ? "er-primary" : key==="full" ? "er-full" : "er-fixed",
  })),[model,s,report,first,end]);
  const rows = lines[0].rows, m = s.metrics[model], last = rows.length-1;
  const index = (date: string) => rows.findIndex(p => p.date>=date);
  const [cursor,move] = useState(() => Math.max(0,index(s.metrics.full.trough)));
  const p = rows[cursor];
  function show(window?: Episode) {
    const start = window ? dates.findIndex(p=>p.date===window.peak) : 0;
    move(Math.max(0,dates.findIndex(p=>p.date===(window?.trough ?? s.metrics.full.trough))-start));
    zoom(window);
  }
  function jump(day: string) {
    if (day>=rows[0].date && day<=rows[last].date) move(index(day));
  }
  function point(event: PointerEvent<HTMLDivElement>) {
    const {left,width} = event.currentTarget.getBoundingClientRect();
    move(Math.min(last,Math.max(0,Math.round(last*(event.clientX-left)/width))));
  }
  const stops: [string,string|null][] = [["满仓谷底",s.metrics.full.trough],["本方案前高",m.peak],
    ["本方案谷底",m.trough],["恢复前高",m.recovery]];
  return <>
    <div className="fl-flex er-zoom">
      <div className="er-legend">{lines.map(l =>
        <span key={l.key} className={l.tone}>{l.label}</span>)}</div>
      <div className="fl-segment">
        <button aria-pressed={!event} onClick={()=>show()}>全阶段</button>
        {s.events.map(e=><button key={e.year} aria-pressed={event===e}
          onClick={()=>show(e)}>{e.year} 年压力区间</button>)}
      </div>
    </div>
    <div className="er-replay">
      <div>
        <div className="er-chart" role="slider" tabIndex={0} aria-label="逐日回放"
          aria-valuemin={0} aria-valuemax={last} aria-valuenow={cursor}
          aria-valuetext={p.date+"，股票仓位 "+pct(p.exposure)+"，净值 "+p.nav.toFixed(3)+"，回撤 "+pct(p.drawdown)}
          onKeyDown={e => {
            const keys: Record<string,number> = {Home:0,End:last,ArrowLeft:cursor-1,ArrowRight:cursor+1,
              ArrowDown:cursor-1,ArrowUp:cursor+1,PageDown:cursor-20,PageUp:cursor+20};
            if (Object.hasOwnProperty.call(keys,e.key)) {
              e.preventDefault();
              move(Math.min(last,Math.max(0,keys[e.key])));
            }
          }} onPointerDown={point} onPointerMove={point}>
          {(Object.keys(bands) as Field[]).map(field => <Band key={field} lines={lines} field={field} cursor={cursor}/>)}
          <time className="er-date">{p.date}</time>
          <i className="er-guide" style={{left:100*cursor/last+"%"}}/>
          <div className="er-ticks">{[0,.5,1].map(x=><span key={x}>{rows[Math.round(last*x)].date.slice(0,event ? 10 : 7)}</span>)}</div>
        </div>
      </div>
      <div className="er-inspector">
        <div className="fl-flex">
          <label>回放日<input type="date" min={rows[0].date} max={rows[last].date} value={p.date}
            onChange={e=>jump(e.target.value)}/></label>
          <div className="er-arrows">
            <button aria-label="前一交易日" disabled={!cursor} onClick={()=>move(cursor-1)}>←</button>
            <button aria-label="后一交易日" disabled={cursor===last} onClick={()=>move(cursor+1)}>→</button>
          </div>
        </div>
        <table aria-label="同日对比">
          <thead><tr><th>方案</th><th>开盘仓位</th><th>净值</th><th>回撤</th></tr></thead>
          <tbody>{lines.map(l => <tr key={l.key}>
            <td className={l.tone}>{l.label}</td><td>{pct(l.rows[cursor].exposure,1)}</td>
            <td>{l.rows[cursor].nav.toFixed(3)}</td><td>{pct(l.rows[cursor].drawdown)}</td>
          </tr>)}</tbody>
        </table>
        {p.date===s.end ? <p>本阶段结束，按开盘价清仓。</p> : <>
          <div className="er-target">
            <small>{p.signal} 收盘后 · {lines[0].label}</small>
            <strong>目标仓位 {pct(p.target,1)} → 开盘后 {pct(p.exposure,1)}</strong>
          </div>
          <div className="er-signals">
            <span>近 20 日波动<b>{pct(p.vol20)}</b></span>
            <span>预测波动<b>{pct(p.forecast)}</b></span>
            <span>滞后 VIX<b>{p.vix.toFixed(2)}</b></span>
          </div>
          <small>波动率已年化，VIX 另滞后一天。各方案使用的信号以规则为准。</small>
        </>}
      </div>
    </div>
    {event ? <EpisodeTable event={event} lines={lines} jump={jump}/> : <div className="er-jumps">{stops.map(([label,date]) =>
      date && date>=s.start && date<=s.end ? <button key={label} onClick={()=>jump(date)}
        aria-pressed={p.date===date}>{label} <b>{date}</b></button> :
        <span key={label}>{date ? "期初净值为前高" : "期末尚未恢复前高"}</span>)}</div>}
    <p className="fl-caption">在图上滑动或按左右键查看同一交易日。选择休市日会跳至下一交易日。净值从 1 开始，按收盘估值，末日开盘清仓。回撤相对各自前高计算，盘中损失可能更大。</p>
  </>;
}

function Compare({report,current,choose}: {report: Snapshot; current: string; choose:(model:string)=>void}) {
  const fields = {annual:"净年化",drawdown:"最大回撤",exposure:"平均仓位",stressAnnual:"双费年化"};
  const columns = (["validation","test"] as const).flatMap(stage =>
    (Object.keys(fields) as (keyof typeof fields)[]).map(key => ({key,stage,label:periods[stage]+fields[key]})));
  return <section className="fl-detail" aria-label="两阶段对比">
    <h2>验证与复核</h2>
    <p>验证期选定「{report.models[report.winner].name}」后保持方案不变。点击方案名称查看逐日回放。</p>
    <table className="er-matrix">
      <thead><tr><th>仓位规则</th>{columns.map(c=><th key={c.label}>{c.label}</th>)}</tr></thead>
      <tbody>{Object.entries(report.models).map(([key,info]) =>
        <tr key={key} className={key===current ? "er-current" : ""}>
          <td><button aria-pressed={key===current} onClick={()=>choose(key)}>{info.name}</button>
            <small>{key===report.winner ? "入选" : info.candidate ? "候选" : "对照"}</small></td>
          {columns.map(c => <td key={c.label} data-col={c.label}>{pct(report.stages[c.stage].metrics[key][c.key])}</td>)}
        </tr>)}</tbody>
    </table>
  </section>;
}

type Recovery = {
  version: string; baseVersion: string; plan: string; rule: string; gates: Snapshot["gates"];
  stages: Record<Period,{original: Metric; recovery: Metric; events: Episode[]}>;
};
type ProxyStudy = {
  start: string; end: string; symbol: string; plan: string;
  metrics: Record<"vol" | "recovery", {drawdown:number; byYear:Record<string,number>}>;
};
const recoveryFields = {
  annual:"净年化",drawdown:"日度最大回撤",exposure:"平均仓位",stressAnnual:"双费年化",
  delayAnnual:"延迟年化",delayDrawdown:"延迟最大回撤",
};
const recoveryKeys = Object.keys(recoveryFields) as (keyof typeof recoveryFields)[];

function RecoveryStudy({version}: {version:string}) {
  const [data,show] = useState<Recovery>();
  const [proxy,setProxy] = useState<ProxyStudy>();
  const [error,fail] = useState(false);
  useEffect(()=>{
    const controller = new AbortController();
    const timeout = window.setTimeout(()=>controller.abort(),20000);
    async function read() {
      const response = await fetch(endpoint+"/recovery",{cache:"no-store",signal:controller.signal});
      if (response.status===404) return;
      if (!response.ok) throw new Error();
      const d: Recovery = await response.json();
      if (d.baseVersion!==version || !d.rule || !d.gates?.length || !d.gates.every(g=>typeof g.pass==="boolean") ||
        ![d.stages.validation,d.stages.test].every(s=>[s.original,s.recovery].every(m=>
          recoveryKeys.every(k=>Number.isFinite(m[k]))) && s.events.every(e=>
          [e.year,e.models.vol.rebound,e.models.recovery.rebound].every(Number.isFinite)))) throw new Error();
      show(d);
      const check = await fetch(endpoint+"/proxy",{cache:"no-store",signal:controller.signal});
      if (!check.ok) throw new Error();
      const p: ProxyStudy = await check.json();
      if (p.plan!==d.plan || p.symbol!=="SPY" || ![p.metrics.vol,p.metrics.recovery].every(m =>
        Number.isFinite(m.drawdown) && Number.isFinite(m.byYear["2008"]))) throw new Error();
      setProxy(p);
    }
    let active = true;
    void read().catch(()=>{ if (active) fail(true); }).finally(()=>window.clearTimeout(timeout));
    return () => { active=false; controller.abort(); window.clearTimeout(timeout); };
  },[version]);
  if (!data) return error ? <p role="status">补充试验暂时无法核对，以上主试验结果不受影响。</p> : null;
  return <details className="fl-detail er-recovery">
    <summary>补充试验 · 反弹时加快恢复仓位</summary>
    <p>查看主试验后追加的假设，仅作事后诊断，未参与选型。{data.rule}</p>
    <table className="er-matrix" aria-label="恢复仓位比较">
      <thead><tr><th>阶段与规则</th>{Object.values(recoveryFields).map(k=><th key={k}>{k}</th>)}</tr></thead>
      <tbody>{(["validation","test"] as const).flatMap(period => (["original","recovery"] as const).map(key=>
        <tr key={period+key}>
          <td>{periods[period]} · {key==="original" ? "原波动预算" : "加快恢复"}</td>
          {recoveryKeys.map(k=><td key={k} data-col={recoveryFields[k]}>{pct(data.stages[period][key][k])}</td>)}
        </tr>))}</tbody>
    </table>
    <p>满仓组合触底后 20 个交易日内，原方案与加快恢复方案的收益分别为
      {[...data.stages.validation.events,...data.stages.test.events].map(e =>
        " "+e.year+" 年 "+pct(e.models.vol.rebound)+" 和 "+pct(e.models.recovery.rebound)).join("，")}。</p>
    <p>沿用主试验门槛，通过 {data.gates.filter(g=>g.pass).length}/{data.gates.length} 项。
      {data.gates.filter(g=>!g.pass).map(g=><span key={g.label}>未达到「{g.label}」。{g.detail}。</span>)}</p>
    {proxy ? <p className="er-warning">
      <strong>早期压力测试只持 SPY，不含选股。</strong>{proxy.start} 至 {proxy.end}，加快恢复后最大回撤从
      {" "}{pct(proxy.metrics.vol.drawdown)} 变为 {pct(proxy.metrics.recovery.drawdown)}，2008 年收益从
      {" "}{pct(proxy.metrics.vol.byYear["2008"])} 变为 {pct(proxy.metrics.recovery.byYear["2008"])}。
    </p> : <p role="status">{error ? "早期宽基压力测试暂时无法核对。" : "正在核对早期宽基压力测试…"}</p>}
    <div className="fl-flex"><small>补充版本 {data.version}</small>
      <a href={endpoint+"/recovery/ledger.csv"} download>下载补充试验账本 ↓</a></div>
  </details>;
}

function Study({report:r}: {report:Snapshot}) {
  const [params,setParams] = useState(() => new URLSearchParams(location.search));
  const select = useRef<HTMLSelectElement>(null);
  const model = Object.keys(r.models).find(k=>k===params.get("model")) ?? r.winner;
  const period = params.get("stage")==="validation" ? "validation" : "test";
  const s = r.stages[period], m = s.metrics[model], full = s.metrics.full;
  function choose(key:string,stage:Period=period,focus=false) {
    const url = new URL(location.href);
    url.searchParams.set("model",key);
    url.searchParams.set("stage",stage);
    history.replaceState(history.state,"",url);
    setParams(url.searchParams);
    if (focus) {
      select.current?.focus({preventScroll:true});
      select.current?.scrollIntoView({block:"start"});
    }
  }
  const rows = [
    ["同池等权年化",pct(s.equalAnnual)],["相对满仓的 β",m.beta.toFixed(2)],
    ["最差单日",pct(m.worstDay)],["最差隔夜",pct(m.worstGap)],
    ["调仓日",m.trades+" 天"],["累计买卖额",m.turnover.toFixed(2)+" 倍"],
    ["双倍成本年化",pct(m.stressAnnual)],["双倍成本最大回撤",pct(m.stressDrawdown)],
    ["晚一天调仓年化",pct(m.delayAnnual)],["晚一天调仓最大回撤",pct(m.delayDrawdown)],
  ];
  const count = r.gates.filter(g=>g.pass).length;
  return <main className="overview-page factor-lab er">
    <header className="page-heading">
      <div>
        <h1>美股仓位与系统性风险</h1>
        <p>第四轮沿用第三轮的同行去偏持股，只调整股票与现金比例。模拟和实盘账户均未改动。</p>
      </div>
      <div className="fl-flex">
        <a className={r.passed ? "fl-tag" : "er-warn"} href="#risk-review">
          {r.models[r.winner].name} · {count}/{r.gates.length} 项通过</a>
        <a href="/round3?market=equity">第三轮选股</a>
        <a href="/system-risk">第五轮系统风险 →</a>
        <a className="er-export" download href={endpoint+"/ledger.csv"}>下载逐日账本 ↓</a>
      </div>
    </header>
    <section className="fl-detail" aria-label="仓位回放">
      <div className="fl-flex er-switch">
        <label>仓位规则<select ref={select} value={model} onChange={e=>choose(e.target.value)}>
          {Object.entries(r.models).map(([key,info])=><option key={key} value={key}>
            {info.name}{key===r.winner ? " · 验证入选" : info.candidate ? "" : " · 对照"}
          </option>)}</select></label>
        <span>{s.start} 至 {s.end} · {s.months} 个月</span>
        <div className="fl-segment">{(["validation","test"] as const).map(k=>
          <button key={k} aria-pressed={period===k} onClick={()=>choose(model,k)}>{periods[k]}</button>)}</div>
      </div>
      <p>{r.models[model].rule}</p>
      <dl className="fl-stats">{([["annual","扣费年化"],["drawdown","日度最大回撤"],
          ["exposure","平均股票仓位"],["volatility","年化波动率"]] as const).map(([key,label]) =>
          <div key={key}><dt>{label}</dt><dd>{pct(m[key])}</dd>
            {model!=="full" && <small>满仓 {pct(full[key])}</small>}</div>)}</dl>
      <Replay key={period} stage={s} model={model} report={r}/>
    </section>
    <div className="er-analysis">
      <section className="fl-detail" aria-label="压力测试">
        <h2>调仓效果与成本</h2>
        <p>{r.models[model].name} · {periods[period]}</p>
        <dl>{rows.map(([label,n])=><div key={label}><dt>{label}</dt><dd>{n}</dd></div>)}</dl>
        <p className="er-matched">以本阶段平均股票仓位 {pct(m.exposure)} 每月再平衡，固定仓位对照的净年化为 {pct(m.matchedAnnual)}，
          最大回撤为 {pct(m.matchedDrawdown)}。所选方案的净年化与它相比{gap(m.annual-m.matchedAnnual)}。</p>
        <p>相较事后同仓位对照，日收益差的算术均值年化后，95% 区间为 {pct(m.timingInterval[0])} 至 {pct(m.timingInterval[1])}。
          {m.timingInterval[0]<=0 && m.timingInterval[1]>=0 && "区间包含零，无法确认择时带来稳定超额。"}</p>
        <p className="fl-caption">按 21 日循环区块重采样 3,000 次。延迟测试将仓位信号推迟一个交易日，双倍成本测试单独计算。β 衡量对原满仓组合收益变化的敏感度。</p>
      </section>
      <section className="fl-detail" id="risk-review" aria-label="入选方案验收">
        <div className="fl-flex">
          <h2>验收 · {r.models[r.winner].name}</h2>
          <span className={r.passed ? "fl-tag" : "er-warn"}>{r.passed ? "通过" : "未通过"} · {count}/{r.gates.length} 项</span>
        </div>
        <ul>{[...r.gates].sort((a,b)=>Number(a.pass)-Number(b.pass)).map((g,i) =>
          <li key={i}><b className={g.pass ? "er-primary" : "er-fail"}>{g.pass ? "通过" : "未过"}</b>
            <span>{g.label}<small>{g.detail}</small></span></li>)}</ul>
        {model!==r.winner && <button onClick={()=>choose(r.winner,"test",true)}>查看入选方案的复核曲线</button>}
      </section>
    </div>
    <Compare report={r} current={model} choose={k=>choose(k,period,true)}/>
    <RecoveryStudy version={r.version}/>
    <section className="fl-detail">
      <h2>数据与限制</h2>{r.notes.map((note,i)=><p key={i}>{note}</p>)}
    </section>
    <footer className="fl-flex">研究版本 {r.version}<a href="/strategy-paper">现有模拟账户 →</a></footer>
  </main>;
}

export function EquityRisk() {
  const [report,setReport] = useState<Snapshot>();
  const [error,fail] = useState("");
  const [attempt,retry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    const timeout = window.setTimeout(()=>controller.abort(),20000);
    fail("");
    async function load() {
      try {
        const response = await fetch(endpoint,{signal:controller.signal,cache:"no-store"});
        const raw = await response.text();
        assertJsonResponse(response.headers.get("content-type"),raw);
        const data = JSON.parse(raw);
        if (!response.ok) throw new Error(data.detail || "无法读取美股仓位研究");
        if (active) setReport(checked(data));
      } catch (e) {
        if (active) fail(controller.signal.aborted ? "读取超时" : String(e));
      } finally { window.clearTimeout(timeout); }
    }
    void load();
    return () => { active=false; controller.abort(); window.clearTimeout(timeout); };
  },[attempt]);
  if (report) return <Study report={report}/>;
  return <main className="overview-page">{error ?
    <div role="alert">{error} <button onClick={()=>retry(attempt+1)}>重试</button></div> :
    <p role="status">正在读取美股仓位研究…</p>}</main>;
}
