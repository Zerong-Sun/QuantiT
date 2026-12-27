import { lazy, Suspense, useEffect, useMemo, useRef, useState } from "react";
import "./FactorLab.css";

const PerspectiveBoard = lazy(() => import("./PerspectiveBoard").then(mod => ({ default: mod.PerspectiveBoard })));

type Reading = { date: string; value: number };
type Market = {
  venue: string; n: number; asof: string; ic: number | null; unit: string;
  series: Reading[]; icSeries?: Reading[]; top: { symbol: string; value: number }[];
  axis?: string; icMonths?: number; lowFirst?: boolean; quantiles?: number[]; selected?: boolean; direction?: number; trainIc?: number; pAdjusted?: number;
};
type Entry = { id: string; name: string; description: string; advice: string };
type Factor = Entry & { group: string; formula: string; source: string; markets: Market[] };
type Month = {
  date: string; net: number; base: number; stress: number | null;
  turnover: number | null; stressBase?: number | null;
};
type Strategy = Entry & {
  venue: string; source: string; series: Month[]; asof?: string;
  holdings?: {symbol: string; weight: number}[];
};
type Project = Entry & { url: string; status: string; evidence: string };
type Research = { focus?: Focus; notes: string[]; strategies: Strategy[]; factors: Factor[]; projects: Project[] };
const sections = { strategies: "策略对比", factors: "因子库", projects: "开源项目" };
type Section = keyof typeof sections;
const venues: Record<string,string> = {
  us:"美股", hk:"港股", cn:"A 股", industry:"美国行业", etf:"美国行业 ETF", apac:"亚太除日本", global:"全球",
};
const venueName = (v: string) => venues[v] || v;
const finite = (x: unknown): x is number => typeof x === "number" && Number.isFinite(x);
const decimal = (x: unknown) => finite(x) ? x.toLocaleString("zh-CN", {maximumFractionDigits:4}) : "—";
const pct = (x: unknown) => finite(x) ? (100*x).toFixed(2)+"%" : "—";
const points = (x: number) => (x>0?"+":"")+(100*x).toFixed(2)+" 个百分点";
const last = <T,>(xs:T[]) => xs[xs.length-1];
const distinct = (xs:string[]) => Array.from(new Set(xs.filter(Boolean)));
const ratio = (x:number) => (x*100).toFixed(1)+"%";

type PlotRow = { date: string; v: number; b?: number };
export function Plot({ data, title, reference, format, bars=false }: {
  data: PlotRow[]; title: string; reference?: string; format:(x:number)=>string; bars?:boolean;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [width,setWidth] = useState(640);
  const [cursor, setCursor] = useState<number>();
  useEffect(() => {
    if (!box.current) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(230, Math.floor(entry.contentRect.width))));
    observer.observe(box.current);
    return () => observer.disconnect();
  }, []);
  if (!data.length) return <p className="fl-empty">所选区间没有有效观测值。</p>;
  const values = data.flatMap(p => finite(p.b) ? [p.v,p.b] : [p.v]);
  const max = Math.max(...values, ...(bars ? [0] : []));
  const min = Math.min(...values, ...(bars ? [0] : []));
  const padding = (max-min)*.06 || Math.abs(max)*.02 || .01;
  const low = min-padding, high = max+padding;
  const left = Math.min(width*.34, Math.max(48, Math.max(format(low).length,format(high).length)*7+8));
  const span = width-left-10;
  const x = (i:number) => left + span*(i+.5)/data.length;
  const y = (n:number) => 12 + 210*(high-n)/(high-low);
  const line = (key:"b"|"v") => data.map((p,i)=>x(i)+","+y(p[key]!)).join(" ");
  const active = Math.min(cursor ?? data.length-1,data.length-1);
  const item = data[active];
  const ticks = Math.max(1,Math.min(data.length-1,Math.floor(span/102)));
  const pointer = (clientX:number) => {
    if (!box.current) return;
    const pos = (clientX-box.current.getBoundingClientRect().left-left)/span;
    setCursor(Math.min(Math.max(Math.floor(pos*data.length),0),data.length-1));
  };
  return <div className="fl-plot" ref={box}>
    <div className="fl-legend">
      <strong>{item.date}</strong>
      <span><i/>{title} <b>{format(item.v)}</b></span>
      {reference && finite(item.b) && <span><i className="fl-gold"/>{reference} <b>{format(item.b)}</b></span>}
    </div>
    <svg viewBox={`0 0 ${width} 256`} role="slider" tabIndex={0} aria-label={title+"，左右方向键切换日期"}
      aria-valuemin={0} aria-valuemax={data.length-1} aria-valuenow={active}
      aria-valuetext={item.date+" "+title+format(item.v)+(finite(item.b)?" "+reference+format(item.b):"")}
      onPointerMove={e => pointer(e.clientX)} onPointerDown={e=>pointer(e.clientX)}
      onPointerLeave={e=>{if(e.pointerType==="mouse")setCursor(undefined);}}
      onKeyDown={e=>{
        if (!["ArrowLeft","ArrowRight","Home","End"].includes(e.key)) return;
        e.preventDefault();
        setCursor(e.key==="Home" ? 0 : e.key==="End" ? data.length-1 :
          Math.max(0,Math.min(data.length-1,active+(e.key==="ArrowLeft"?-1:1))));
      }}>
      {[0,1,2,3,4].map(i=>{
        const n = low+(high-low)*i/4;
        return <g key={i}><line x1={left} x2={width-10} y1={y(n)} y2={y(n)} stroke="#e6ede9"/>
          <text x={left-7} y={y(n)+4} textAnchor="end">{format(n)}</text></g>;
      })}
      {low<0 && high>0 && <line x1={left} x2={width-10} y1={y(0)} y2={y(0)} stroke="#a3b3ab"/>}
      {reference && <polyline points={line("b")} fill="none" stroke="#b67828" strokeWidth={2} strokeDasharray="6 3"/>}
      {bars ? data.map((p,i)=><line key={p.date} x1={x(i)} x2={x(i)} y1={y(0)} y2={y(p.v)}
        stroke={p.v>=0?"#2c8467":"#be665a"} strokeWidth={Math.max(1,Math.min(28,span/data.length*.7))}/>) :
        <polyline points={line("v")} fill="none" stroke="#087253" strokeWidth={2.4} strokeLinejoin="round"/>}
      <line x1={x(active)} x2={x(active)} y1="10" y2="225" stroke="#829f90" strokeDasharray="3 4"/>
      {finite(item.b) && <circle cx={x(active)} cy={y(item.b)} r="4" fill="#b67828" stroke="white"/>}
      <circle cx={x(active)} cy={y(item.v)} r="4.5" fill="#087253" stroke="white"/>
      {Array.from({length:data.length===1?1:ticks+1},(_,i)=>{
        const k = Math.round(i*(data.length-1)/ticks);
        return <text key={k} y="245" x={x(k)} textAnchor={i===0?"start":i===ticks?"end":"middle"}>{data[k].date}</text>;
      })}
    </svg>
  </div>;
}

function Metrics({ entries }: { entries: [string,string][] }) {
  return <dl className="fl-stats">{entries.map(([key,value])=><div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}</dl>;
}

function Evidence({ source, advice }: { source:string; advice:string }) {
  return <>
    {advice && <div className="fl-note"><h3>研究建议</h3>{advice}</div>}
    {source && <details className="fl-source"><summary>数据来源与方法</summary>
      {/^https?:\/\/\S+$/.test(source) ? <a href={source} target="_blank" rel="noreferrer">{source} ↗</a> : <p>{source}</p>}
    </details>}
  </>;
}

const COMPARE_LIMIT = 8;
type SortKey = "name" | "return" | "drawdown" | "ic" | "asof";

function strategyMetrics(entry: Strategy) {
  const series = entry.series.filter(r => finite(r.net) && finite(r.base));
  if (!series.length) return { months: 0, total: null as number | null, excess: null as number | null, drawdown: null as number | null, annual: null as number | null, asof: entry.asof || "" };
  const { nav, base, drawdown } = strategyStats(series, false);
  return {
    months: series.length,
    total: nav / 100 - 1,
    excess: (nav - base) / 100,
    drawdown,
    annual: series.length >= 12 ? (nav / 100) ** (12 / series.length) - 1 : null,
    asof: last(series).date,
  };
}

function factorMarket(entry: Factor, venue: string) {
  return entry.markets.find(m => !venue || m.venue === venue) ?? entry.markets[0];
}

function factorMetrics(entry: Factor, venue: string) {
  const market = factorMarket(entry, venue);
  return {
    ic: market && finite(market.ic) ? market.ic : null,
    n: market && finite(market.n) ? market.n : null,
    asof: market?.asof || "",
    venue: market?.venue || "",
    selected: !!market?.selected,
  };
}

function compareValue(value: number | null, kind: "pct" | "num" | "text", text = "") {
  if (kind === "text") return text || "—";
  if (value === null) return "—";
  return kind === "pct" ? pct(value) : decimal(value);
}

function strategyStats(data: Month[], stress:boolean) {
  let nav = 100, base = 100, peak = 100, bPeak = 100;
  const path = data.map(r=>{
    const net = stress ? r.stress! : r.net, ref=stress ? r.stressBase! : r.base;
    nav *= 1+net; base *= 1+ref;
    peak = Math.max(peak,nav); bPeak = Math.max(bPeak,base);
    return {date:r.date, net, ref, nav, base, dd:nav/peak-1, bdd:base/bPeak-1, turnover:r.turnover};
  });
  return {path, nav, base, drawdown:Math.min(0,...path.map(r=>r.dd))};
}

function StrategyPanel({ entry }: {entry:Strategy}) {
  const [mode, change] = useState("净值");
  const [period, setPeriod] = useState("全部");
  const [stress, setStress] = useState(false);
  const series = entry.series.filter(r=>finite(r.net)&&finite(r.base));
  const data = period==="全部" ? series : period==="近12个月" ? series.slice(-12) : series.filter(r=>r.date>=period.slice(0,4));
  const supported = data.length>0 && data.every(r=>finite(r.stress) && finite(r.stressBase));
  const doubled = supported && stress;
  const {path,nav,base,drawdown} = strategyStats(data,doubled);
  const plot = path.map(r => mode==="月收益" ? {date:r.date,v:r.net,b:r.ref} :
    mode==="回撤" ? {date:r.date,v:r.dd,b:r.bdd} : {date:r.date,v:r.nav,b:r.base});
  if (mode==="净值" && plot.length) plot.unshift({date:"起点",v:100,b:100});
  return <>
    <div className="fl-flex"><span className="fl-tag">{venueName(entry.venue)}</span>
      {series.length>0 && <span>{series[0].date} 至 {last(series).date}</span>}</div>
    <h2>{entry.name}</h2><p>{entry.description}</p>
    {!!series.length && <div className="fl-flex fl-controls">
      <div className="fl-segment">{["净值","回撤","月收益"].map(m=>
        <button key={m} aria-pressed={mode===m} onClick={()=>change(m)}>{m}</button>)}</div>
      <select aria-label="策略分析区间" value={period} onChange={e=>setPeriod(e.target.value)}>
        {["全部","2024 年起","2026 年起","近12个月"].map(p=><option key={p}>{p}</option>)}
      </select>
      <label><input type="checkbox" checked={doubled} disabled={!supported} onChange={e=>setStress(e.target.checked)}/>
        {supported?"双倍交易成本":"无双倍成本对照"}</label>
    </div>}
    {!data.length ? <p className="fl-empty">暂无该区间的策略与基准配对收益。</p> : <>
      <Metrics entries={[["累计收益",pct(nav/100-1)],["累计超额",points((nav-base)/100)],
        ["年化收益",data.length>=12?pct((nav/100)**(12/data.length)-1):"不足一年"],["月末最大回撤",pct(drawdown)]]}/>
      <Plot key={entry.id+period+mode} data={plot} title="策略" reference="基准" format={mode==="净值"?v=>v.toFixed(1):pct} bars={mode==="月收益"}/>
      <p className="fl-caption">{data[0].date} 至 {last(data).date} · {data.length} 个月 · {mode==="净值"?"起始净值 100":mode==="回撤"?"相对区间内历史峰值":"柱形为策略，虚线为基准"} · 累计超额按区间收益相减</p>
      <details><summary>逐月查看收益与换手</summary><div className="fl-table"><table>
        <thead><tr>{["月份","策略","基准","净值","回撤","换手率"].map(k=><th key={k}>{k}</th>)}</tr></thead>
        <tbody>{[...path].reverse().map(r=><tr key={r.date}><td>{r.date}</td><td>{pct(r.net)}</td><td>{pct(r.ref)}</td>
          <td>{r.nav.toFixed(2)}</td><td>{pct(r.dd)}</td><td>{pct(r.turnover)}</td></tr>)}</tbody>
      </table></div></details>
    </>}
    {!!entry.holdings?.length && <details open><summary>模拟候选权重 · {entry.asof} · {entry.holdings.length} 只 · 不含实际委托</summary>
      <div className="fl-picks">{entry.holdings.map(h=><span key={h.symbol}>{h.symbol} <b>{pct(h.weight)}</b></span>)}</div>
    </details>}
    <Evidence advice={entry.advice} source={entry.source}/>
  </>;
}

type Variant = {
  id: string; name: string; series: Month[];
  trimmed?: number; lower?: number; upper?: number;
  annual: number | null; base: number | null; stress: number | null; stressBase: number | null;
  drawdown: number | null; vol: number | null; tracking: number | null; turnover: number | null;
};
type FocusItem = {
  id: string; name: string; venue: string; asof: string; advice: string;
  progress?: {decisions:number; completed:number; required:number; pending:string[]; ready:boolean};
  researchNotes?: string[];
  forward?: {month:string; dates:string[]; holdings:number; baseline:number}[];
  recordedAt?: string; earliestTrade?: string; months: number; forwardMonths: number; variants: Variant[];
  sectors: {name: string; weight: number; base: number; contribution: number}[];
  contributors: {symbol: string; contribution: number}[];
  holdings: {symbol: string; weight: number}[];
};
type Focus = {notes: string[]; items: FocusItem[]};

function Attribution({item}: {item:FocusItem}) {
  const [mode,setMode] = useState("行业偏离");
  const sectors = item.sectors ?? [];
  const rows = mode==="个股贡献"
    ? (item.contributors ?? []).map(c=>({label:c.symbol,value:c.contribution,detail:""}))
    : sectors.map(s=>({
      label:s.name, value:mode==="行业偏离" ? s.weight-s.base : s.contribution,
      detail:mode==="行业偏离" ? pct(s.weight)+" / "+pct(s.base) : "",
    }));
  rows.sort((a,b)=>Math.abs(b.value)-Math.abs(a.value));
  const scale = Math.max(.00001,...rows.map(r=>Math.abs(r.value)).filter(finite));
  return <section className="fl-block">
    <h3>风险归因 · {item.variants?.[0]?.name}</h3>
    <div className="fl-segment fl-attribution-toggle">
      {["行业偏离","行业贡献","个股贡献"].map(k=>
        <button key={k} aria-pressed={mode===k} onClick={()=>setMode(k)}>{k}</button>)}
    </div>
    <p className="fl-caption">{mode==="行业偏离"
      ? "末期历史权重（策略 / 基准），条形为两者之差。"
      : "各月相对基准的毛收益贡献相加，未扣交易成本，未按复利计算。"}
      按绝对值排序，单位为百分点。</p>
    {rows.length ? <div className="fl-attribution" key={mode}>
      {rows.map(r=><div key={r.label}>
        <span>{r.label}{r.detail && <small>{r.detail}</small>}</span>
        <span className="fl-track">{finite(r.value) && <i style={{width:ratio(Math.abs(r.value)/scale/2),
          ...(r.value<0 ? {right:"50%",background:"#b65c47"} : {left:"50%"})}}/>}</span>
        <b>{finite(r.value)?(r.value>0?"+":"")+(r.value*100).toFixed(2):"—"}</b>
      </div>)}
    </div> : <p className="fl-empty">暂无{mode}数据。</p>}
  </section>;
}

function FocusDetail({item}: {item:FocusItem}) {
  const [chosen,select] = useState("");
  const variants = item.variants ?? [];
  const active = variants.find(v=>v.id===chosen) ?? variants[0];
  return <article className="fl-detail">
    <div className="fl-flex">
      <h2>{item.name}</h2><span className="fl-tag">信号截至 {item.asof || "待更新"}</span>
    </div>
    <p>历史回放 {decimal(item.months)} 个月 · 前瞻记录 {decimal(item.forwardMonths)} 个月
      {item.forwardMonths===0 && "，尚无完整前瞻月份"}</p>
    {item.progress && <div className="fl-block">
      <h3>晋级评估进度 · {item.progress.completed} / {item.progress.required} 次</h3>
      <progress aria-label="已核实月度换仓" max={item.progress.required} value={item.progress.completed} style={{width:"100%",accentColor:"#118574"}}/>
      <p>已登记 {item.progress.decisions} 期目标 · {item.progress.pending.length} 期待结算 · {item.progress.ready?"可开展晋级评估，尚未自动晋级":"继续前瞻观察"}</p>
    </div>}
    <p className="fl-caption">记录时间（UTC） {item.recordedAt || "待记录"} · 最早允许观察成交日期 {item.earliestTrade || "待确定"}，尚需核实成交。</p>
    {!!item.forward?.length && <div className="fl-table">
      <table aria-label="前瞻观察收益"><thead><tr><th>已核对开盘区间</th><th>目标组合</th><th>同池等权</th></tr></thead>
        <tbody>{item.forward.map(row=><tr key={row.month}><td>{row.dates.join(" 至 ")}</td>
          <td>{pct(row.holdings)}</td><td>{pct(row.baseline)}</td></tr>)}</tbody>
      </table>
      <p className="fl-caption">逐期独立估值，含建仓和平仓成本。首期可能不足一个月。</p>
    </div>}
    <Evidence source="" advice={item.advice}/>
    {active ? <>
      {!!item.researchNotes?.length && <div className="fl-block"><h3>扩展研究</h3>
        {item.researchNotes.map((note,i)=><p key={i}>{note}</p>)}</div>}
      <h3>历史方案对比</h3>
      <div className="fl-table fl-variants" tabIndex={0} role="region" aria-label="横向滚动查看风险数据">
        <table aria-label="历史方案对比">
          <thead><tr>{["方案及回放区间","年化收益","基准年化","双倍成本年化","双倍成本基准","最大回撤","年化波动","年化跟踪误差","月均双边成交比例"].map(h=><th key={h}>{h}</th>)}</tr></thead>
          <tbody>{variants.map(v=><tr key={v.id} className={active===v?"fl-current":""}>
            <td><button aria-pressed={active===v} onClick={()=>select(v.id)}>{v.name}</button>
              {!!v.series?.length && <small>{v.series[0].date} 至 {last(v.series).date}</small>}</td>
            {[v.annual,v.base,v.stress,v.stressBase,v.drawdown,v.vol,v.tracking,v.turnover].map((n,i)=><td key={i}>{pct(n)}</td>)}
          </tr>)}</tbody>
        </table>
      </div>
      <p className="fl-caption">选择方案查看曲线和稳健性检验。各方案回放区间可能不同，归因固定为原策略全期。</p>
      <div className="fl-robustness">
        <div><h3>{active.name} · 剔除最佳三个月后</h3>
          <strong>{finite(active.trimmed)?points(active.trimmed):"—"}</strong>
          <small>按月主动收益剔除最高三个月，再计算策略与基准的复合年化收益差。</small>
        </div>
        <div><h3>算术年化主动收益的 95% 区间</h3>
          <strong>{finite(active.lower) && finite(active.upper) ? pct(active.lower)+" 至 "+pct(active.upper) : "—"}</strong>
          <small>按六个月区块重采样估算。区间包含零时，样本不足以确认收益方向。</small>
        </div>
      </div>
      <div className="fl-focus-columns">
        <section className="fl-block">
          <StrategyPanel key={active.id} entry={{id:active.id,name:active.name,venue:item.venue,
            series:active.series ?? [],description:"",advice:"",source:""}}/>
        </section>
        <Attribution item={item}/>
      </div>
    </> : <p className="fl-empty">暂无历史对照方案。</p>}
    <section className="fl-block">
      <h3>影子研究目标 · {item.holdings?.length ?? 0} 只</h3>
      <small>信号截至 {item.asof || "待更新"}。仅列目标权重，不代表成交或实际持仓。</small>
      <div className="fl-picks">{item.holdings?.map(h=><span key={h.symbol}>{h.symbol} <b>{pct(h.weight)}</b></span>)}</div>
    </section>
  </article>;
}

function FocusPanel({snapshot}: {snapshot?:Focus}) {
  const [chosen,select] = useState("");
  const items = snapshot?.items ?? [];
  const active = items.find(i=>i.id===chosen) ?? items[0];
  return <div className="fl-focus">
    {!!snapshot?.notes?.length && <ul className="fl-notes">{snapshot.notes.map((n,i)=><li key={i}>{n}</li>)}</ul>}
    {!active ? <p className="fl-empty" role="status">暂无重点跟踪快照。仍可查询策略、因子和开源项目。</p> : <>
      <div className="fl-focus-cards">
        {items.map(item=>{
          const v = item.variants?.[0];
          return <button key={item.id} aria-pressed={item===active} onClick={()=>select(item.id)}>
            <span>{venueName(item.venue)} · 前瞻 {decimal(item.forwardMonths)} 个月</span>
            <strong>{item.name}</strong>
            <span>历史年化 <b>{pct(v?.annual)}</b>　基准 <b>{pct(v?.base)}</b></span>
            <span>最大回撤 <b>{pct(v?.drawdown)}</b>　历史 {decimal(item.months)} 个月</span>
          </button>;
        })}
      </div>
      <FocusDetail key={active.id} item={active}/>
    </>}
  </div>;
}

function FactorPanel({entry, filter}:{entry:Factor; filter:string}) {
  const [venue,setVenue] = useState(filter);
  const [months,setMonths] = useState(36);
  const m = entry.markets.find(x=>x.venue===venue) ?? entry.markets[0];
  const [showIc,setShowIc] = useState(false);
  const showingIc = showIc && !!m?.icSeries?.length;
  const series = (showingIc ? m.icSeries : m?.series)?.filter(s=>finite(s.value)) ?? [];
  const plot = series.slice(-months).map(s=>({date:s.date,v:s.value}));
  const ic = m?.unit.includes("IC");
  const title = showingIc ? "月度 Rank IC" : ic || m?.unit.includes("月度") ? m.unit : "截面中位数"+(m?.unit?"（"+m.unit+"）":"");
  const returns = m?.unit.includes("月度") && m.unit.includes("收益");
  const quantiles = m?.quantiles ?? [];
  const scale = Math.max(.00001,...quantiles.filter(finite).map(Math.abs));
  return <>
    <span className="fl-tag">{entry.group}</span>
    <h2>{entry.name}</h2><p>{entry.description}</p>
    {entry.formula && <p className="fl-formula">{entry.formula}</p>}
    {m ? <>
      <div className="fl-flex fl-controls">
        <div className="fl-segment">{entry.markets.map(v=>
          <button key={v.venue} aria-pressed={v.venue===m.venue} onClick={()=>setVenue(v.venue)}>{venueName(v.venue)}</button>)}</div>
        {!!m.icSeries?.length && <div className="fl-segment">
          <button aria-pressed={!showingIc} onClick={()=>setShowIc(false)}>截面中位数</button>
          <button aria-pressed={showingIc} onClick={()=>setShowIc(true)}>月度 Rank IC</button>
        </div>}
        {series.length>0 && <select aria-label="因子图表区间" value={months} onChange={e=>setMonths(Number(e.target.value))}>
          <option value={12}>最近 12 期</option><option value={36}>最近 36 期</option><option value={0}>全部记录</option>
        </select>}
      </div>
      <Metrics entries={returns ? [
        ["数据截至",m.asof || "—"],["图中月份",decimal(plot.length)],
        ["区间月均收益",plot.length?decimal(plot.reduce((sum,r)=>sum+r.v,0)/plot.length)+"%":"—"],
        ["正收益月份占比",plot.length?pct(plot.filter(r=>r.v>0).length/plot.length):"—"],
      ] : [
        [ic?"末次决策月":m.axis==="fiscalYear"?"财年截止":"数据截至",m.asof || "—"],["截面标的数",decimal(m.n)],[ic?"留出期平均 IC":"月均 Rank IC",decimal(m.ic)],
        finite(m.pAdjusted)?["校正后 p 值",decimal(m.pAdjusted)]:["最新观测值",decimal(last(series)?.value)+(series.length && !showingIc && m.unit!=="原值" && m.unit.length<=3?m.unit:"")],
      ]}/>
      {m.axis==="fiscalYear" && <p className="fl-caption">按财年展示，缺少可靠的公告时间，不能用于时点回测。</p>}
      {m.axis==="asOf" && <p className="fl-caption">按可用日期展示 · IC 有效期数 {m.icMonths ?? "—"} · {m.lowFirst?"低值优先":"高值优先"}</p>}
      {typeof m.selected==="boolean" && <p className="fl-caption">{m.selected?"训练期筛选入选":"未入选本轮组合"}
        {finite(m.trainIc) && " · 训练期 IC "+decimal(m.trainIc)}
        {m.direction && (m.direction<0?" · 低值优先":" · 高值优先")} · 图中按收益月份展示，IC 衡量因子排名与后续收益排名的相关性</p>}
      {plot.length ? <Plot key={m.venue+months+title} title={title} format={decimal} data={plot} bars={showingIc || ic || returns}/> :
        <p className="fl-empty">该市场暂无可绘制的时间序列。</p>}
      {quantiles.length>0 && <div className="fl-block">
        <h3>分组月均毛收益</h3>
        <div className="fl-groups">{quantiles.map((q,i)=><div key={i}>
          <span>{i===0?"低值":i===quantiles.length-1?"高值":"Q"+(i+1)}</span>
          <div>{finite(q) && <i style={{height:ratio(Math.abs(q)/scale/2),...(q>=0?{bottom:"50%"}:{top:"50%",background:"#bc6053"})}}/>}</div>
          <b>{pct(q)}</b>
        </div>)}</div><small>按因子原值由低到高分组，未扣交易费用。</small>
      </div>}
      {!!m.top?.length && <div className="fl-block"><h3>最新截面 · 原值较高的标的</h3>
        <div className="fl-picks">{m.top.map(t=><span key={t.symbol}>{t.symbol} <b>{decimal(t.value)}{!ic && m.unit!=="原值" && m.unit.length<=3?m.unit:""}</b></span>)}</div>
        <small>按原值展示，仅供核对。低值优先的策略会反向排序。</small>
      </div>}
    </> : <p className="fl-empty">仅收录因子定义，暂无本地实测结果。</p>}
    <Evidence advice={entry.advice} source={entry.source}/>
  </>;
}

function ProjectPanel({entry}:{entry:Project}) {
  return <>
    <span className="fl-tag">{entry.status}</span>
    <h2>{entry.name}</h2><p>{entry.description}</p>
    <div className="fl-block"><h3>接入与验证记录</h3><p>{entry.evidence || "暂无验证记录"}</p></div>
    <Evidence source="" advice={entry.advice}/>
    {/^https?:\/\//.test(entry.url) && <a href={entry.url} target="_blank" rel="noreferrer">查看项目文档与源码 ↗</a>}
  </>;
}

type Item = Factor | Strategy | Project;
const marketsOf = (e:Item) => "markets" in e ? e.markets.map(m=>m.venue) : "venue" in e ? [e.venue] : [];
const category = (e:Item) => "group" in e ? e.group : "status" in e ? e.status : "";
const identity = (e:Item) => JSON.stringify([e.id,category(e),marketsOf(e)]);
const subtitle = (e:Item) => "markets" in e ? e.group+" · "+(e.markets.length?marketsOf(e).map(venueName).join(" / "):"仅定义") :
  "venue" in e ? venueName(e.venue)+" · "+e.series.length+" 个月" : e.status;

function Catalog({data,section}:{data:Research;section:Section}) {
  const [query,search] = useState("");
  const [venue,setVenue] = useState("");
  const [group,setGroup] = useState("");
  const [chosen,select] = useState("");
  const [page,go] = useState(0);
  const [tested,setTested] = useState(false);
  const [selectedOnly,setSelectedOnly] = useState(false);
  const [sort,setSort] = useState<SortKey>("name");
  const [pageSize,setPageSize] = useState(22);
  const [picked,setPicked] = useState<string[]>([]);
  const [view,setView] = useState<"detail"|"compare">("detail");
  const entries:Item[] = data[section];
  const categories = distinct(entries.map(category));
  const markets = distinct(entries.flatMap(marketsOf));
  const q = query.trim().toLowerCase();
  const filtered = entries.filter(e=>(!group || category(e)===group) && (!venue || marketsOf(e).includes(venue))
    && (!selectedOnly || ("markets" in e && e.markets.some(m=>(!venue || m.venue===venue) && m.selected)))
    && (!tested || ("markets" in e && e.markets.some(m=>(!venue || m.venue===venue) && m.series?.length)))
    && (!q || [e.name,e.id,e.description,subtitle(e),"formula" in e?e.formula:""].join(" ").toLowerCase().includes(q)));
  const visible = [...filtered].sort((a,b)=>{
    if (sort==="name") return a.name.localeCompare(b.name,"zh-CN");
    const metric = (item:Item) => {
      if (sort==="return" && "venue" in item && "series" in item) return strategyMetrics(item).total;
      if (sort==="drawdown" && "venue" in item && "series" in item) return strategyMetrics(item).drawdown;
      if (sort==="ic" && "markets" in item) return factorMetrics(item, venue).ic;
      if (sort==="asof") {
        if ("venue" in item && "series" in item) return strategyMetrics(item).asof;
        if ("markets" in item) return factorMetrics(item, venue).asof;
      }
      return null;
    };
    const left = metric(a), right = metric(b);
    if (typeof left==="string" || typeof right==="string") return String(right||"").localeCompare(String(left||""));
    if (left===null && right===null) return a.name.localeCompare(b.name,"zh-CN");
    if (left===null) return 1;
    if (right===null) return -1;
    return right-left;
  });
  const size = pageSize<=0 ? Math.max(visible.length,1) : pageSize;
  const rows = visible.slice(page*size,(page+1)*size);
  const active = visible.find(r=>identity(r)===chosen) ?? rows[0];
  const selected = picked.map(id=>entries.find(e=>identity(e)===id)).filter((e): e is Item => !!e);
  function reset(){go(0);select("");}
  function togglePick(item:Item){
    const id = identity(item);
    setPicked(current => current.includes(id) ? current.filter(x=>x!==id) : current.length>=COMPARE_LIMIT ? current : [...current,id]);
  }
  const sortOptions: [SortKey,string][] = section==="strategies"
    ? [["name","名称"],["return","累计收益"],["drawdown","最大回撤（较小优先）"],["asof","数据截至"]]
    : section==="factors"
      ? [["name","名称"],["ic","Rank IC"],["asof","数据截至"]]
      : [["name","名称"]];
  return <>
    <div className="fl-compare-bar">
      <div className="fl-flex">
        <strong>已选 {selected.length} / {COMPARE_LIMIT} 项用于对比</strong>
        <div className="fl-segment">
          <button aria-pressed={view==="detail"} onClick={()=>setView("detail")}>单项详情</button>
          <button aria-pressed={view==="compare"} onClick={()=>setView("compare")} disabled={selected.length<2}>对比视图</button>
        </div>
      </div>
      <div className="fl-flex">
        <button onClick={()=>setPicked(rows.map(identity).slice(0,COMPARE_LIMIT))} disabled={!rows.length}>选择本页</button>
        <button onClick={()=>setPicked([])} disabled={!picked.length}>清空对比</button>
      </div>
      {!!selected.length && <div className="fl-picks">{selected.map(item=>
        <button key={identity(item)} onClick={()=>togglePick(item)}>{item.name} ×</button>)}</div>}
    </div>
    <div className="fl-layout">
    <aside>
      <div className="fl-filters">
        <input aria-label="搜索研究目录" type="search" placeholder="搜索名称、代号或关键词" value={query} onChange={e=>{search(e.target.value);reset();}}/>
        {markets.length>0 && <select aria-label="研究市场" value={venue} onChange={e=>{setVenue(e.target.value);reset();}}>
          <option value="">全部市场</option>{markets.map(m=><option key={m} value={m}>{venueName(m)}</option>)}</select>}
        {categories.length>0 && <select aria-label="研究分类" value={group} onChange={e=>{setGroup(e.target.value);reset();}}>
          <option value="">{section==="projects"?"全部状态":"全部分类"}</option>{categories.map(c=><option key={c}>{c}</option>)}</select>}
        <select aria-label="研究排序" value={sort} onChange={e=>{setSort(e.target.value as SortKey); go(0);}}>
          {sortOptions.map(([id,label])=><option key={id} value={id}>按{label}排序</option>)}
        </select>
        <select aria-label="每页条数" value={pageSize} onChange={e=>{setPageSize(Number(e.target.value)); go(0);}}>
          <option value={22}>每页 22 项</option>
          <option value={50}>每页 50 项</option>
          <option value={0}>显示全部匹配项</option>
        </select>
        {section==="factors" && <label><input type="checkbox" checked={selectedOnly} onChange={e=>{setSelectedOnly(e.target.checked);reset();}}/>仅看训练期入选</label>}
        {section==="factors" && <label><input type="checkbox" checked={tested} onChange={e=>{setTested(e.target.checked);reset();}}/>仅看有实测序列的因子</label>}
      </div>
      <div className="fl-flex fl-count" aria-live="polite"><span>匹配 {visible.length} 项</span>
        {visible.length>size && <div><button aria-label="研究目录上一页" disabled={!page} onClick={()=>go(page-1)}>‹</button>
          {page+1} / {Math.ceil(visible.length/size)}
          <button aria-label="研究目录下一页" disabled={(page+1)*size>=visible.length} onClick={()=>go(page+1)}>›</button></div>}</div>
      <div className="fl-list" key={[page,query,group,venue,String(tested),String(selectedOnly),sort,String(pageSize)].join("-")}>{rows.map(r=>
        <div className="fl-list-row" key={identity(r)}>
          <label className="fl-pick">
            <input type="checkbox" aria-label={"对比 "+r.name} checked={picked.includes(identity(r))}
              disabled={!picked.includes(identity(r)) && picked.length>=COMPARE_LIMIT}
              onChange={()=>togglePick(r)}/>
          </label>
          <button aria-pressed={active===r} onClick={()=>{select(identity(r)); setView("detail");}}>
            <strong>{r.name}</strong><small>{subtitle(r)}</small>
            {"venue" in r && "series" in r ? <small>累计 {pct(strategyMetrics(r).total)} · 回撤 {pct(strategyMetrics(r).drawdown)}</small> : null}
            {"markets" in r ? <small>IC {decimal(factorMetrics(r, venue).ic)}</small> : null}
          </button>
        </div>)}</div>
    </aside>
    {view==="compare" && selected.length>=2 ? <ComparePanel items={selected} venue={venue} section={section}/> :
    <article className="fl-detail">
      {!active ? <p className="fl-empty">没有匹配项。请调整关键词或筛选条件。</p> :
        "markets" in active ? <FactorPanel key={identity(active)+venue+String(selectedOnly)} entry={active} filter={venue || (selectedOnly ? active.markets.find(m=>m.selected)?.venue ?? "" : "")}/> :
        "venue" in active ? <StrategyPanel key={identity(active)} entry={active}/> :
        <ProjectPanel entry={active}/>}
    </article>}
  </div>
  </>;
}

function ComparePanel({items, venue, section}:{items:Item[]; venue:string; section:Section}) {
  const strategies = items.filter((item): item is Strategy => "venue" in item && "series" in item);
  const factors = items.filter((item): item is Factor => "markets" in item);
  const projects = items.filter((item): item is Project => "status" in item && !("markets" in item) && !("series" in item));
  const factorVenues = distinct(factors.flatMap(item => item.markets.map(m => m.venue)));
  return <section className="fl-compare" aria-label="组合对比">
    <h2>组合与对照</h2>
    <p className="fl-caption">只使用目录里已有的序列和字段。策略收益来自历史月度回放，不是交易台或前瞻模拟账户收益。缺测的格子显示为 —。</p>
    {!!strategies.length && <>
      <h3>策略对照表</h3>
      <div className="fl-table fl-variants" tabIndex={0} role="region" aria-label="策略对照表">
        <table>
          <thead><tr>{["策略","市场","月数","累计收益","累计超额","年化收益","月末最大回撤","截至"].map(h=><th key={h}>{h}</th>)}</tr></thead>
          <tbody>{strategies.map(item=>{
            const m = strategyMetrics(item);
            return <tr key={identity(item)}>
              <td>{item.name}</td><td>{venueName(item.venue)}</td><td>{m.months || "—"}</td>
              <td>{compareValue(m.total,"pct")}</td><td>{m.excess===null?"—":points(m.excess)}</td>
              <td>{m.annual===null?(m.months?"不足一年":"—"):pct(m.annual)}</td>
              <td>{compareValue(m.drawdown,"pct")}</td><td>{m.asof || "—"}</td>
            </tr>;
          })}</tbody>
        </table>
      </div>
      {strategies.length>=2 && <div className="fl-table fl-matrix" tabIndex={0} role="region" aria-label="策略收益差矩阵">
        <h3>累计收益差矩阵</h3>
        <p className="fl-caption">格子为行策略累计收益减去列策略累计收益，单位为收益本身。区间或市场不同的策略仍分列，便于对照，但不能当成同一账户。</p>
        <table>
          <thead><tr><th>行 \\ 列</th>{strategies.map(item=><th key={identity(item)}>{item.name}</th>)}</tr></thead>
          <tbody>{strategies.map(row=>{
            const left = strategyMetrics(row).total;
            return <tr key={identity(row)}><th>{row.name}</th>{strategies.map(col=>{
              const right = strategyMetrics(col).total;
              const diff = left===null || right===null ? null : left-right;
              return <td key={identity(col)}>{diff===null?"—":points(diff)}</td>;
            })}</tr>;
          })}</tbody>
        </table>
      </div>}
    </>}
    {!!factors.length && <>
      <h3>因子对照表</h3>
      <div className="fl-table fl-variants" tabIndex={0} role="region" aria-label="因子对照表">
        <table>
          <thead><tr>{["因子","分类","市场","Rank IC","截面数","截至","训练期入选"].map(h=><th key={h}>{h}</th>)}</tr></thead>
          <tbody>{factors.map(item=>{
            const m = factorMetrics(item, venue);
            return <tr key={identity(item)}>
              <td>{item.name}</td><td>{item.group}</td><td>{m.venue?venueName(m.venue):"—"}</td>
              <td>{compareValue(m.ic,"num")}</td><td>{compareValue(m.n,"num")}</td>
              <td>{m.asof || "—"}</td><td>{m.selected?"是":"否"}</td>
            </tr>;
          })}</tbody>
        </table>
      </div>
      {factorVenues.length>0 && <div className="fl-table fl-matrix" tabIndex={0} role="region" aria-label="因子市场 IC 矩阵">
        <h3>因子 × 市场 Rank IC</h3>
        <p className="fl-caption">只填目录中已公布的 IC。没有该市场实测时留空。</p>
        <table>
          <thead><tr><th>因子</th>{factorVenues.map(v=><th key={v}>{venueName(v)}</th>)}</tr></thead>
          <tbody>{factors.map(item=><tr key={identity(item)}>
            <th>{item.name}</th>
            {factorVenues.map(v=>{
              const market = item.markets.find(m=>m.venue===v);
              return <td key={v}>{market && finite(market.ic)?decimal(market.ic):"—"}</td>;
            })}
          </tr>)}</tbody>
        </table>
      </div>}
    </>}
    {!!projects.length && <>
      <h3>开源项目对照</h3>
      <div className="fl-table" tabIndex={0}>
        <table>
          <thead><tr>{["项目","状态","说明"].map(h=><th key={h}>{h}</th>)}</tr></thead>
          <tbody>{projects.map(item=><tr key={identity(item)}><td>{item.name}</td><td>{item.status}</td><td>{item.evidence || item.description}</td></tr>)}</tbody>
        </table>
      </div>
    </>}
    {section==="strategies" && !strategies.length ? <p className="fl-empty">当前选择里没有可对比的策略序列。</p> : null}
  </section>;
}

export function FactorLab() {
  const [data,setData] = useState<Research>();
  const [section,setSection] = useState<Section | "focus" | "matrix">("strategies");
  const matrixRows = useMemo(() => {
    if (!data) return [];
    const factors = data.factors.flatMap(factor => factor.markets.map(market => ({
      kind: "factor", id: factor.id, name: factor.name, group: factor.group, venue: market.venue,
      ic: market.ic, n: market.n, asof: market.asof, selected: Boolean(market.selected),
      trainIc: market.trainIc ?? null, pAdjusted: market.pAdjusted ?? null,
    })));
    const strategies = data.strategies.flatMap(strategy => strategy.series.map(row => ({
      kind: "strategy", id: strategy.id, name: strategy.name, group: "strategy", venue: strategy.venue,
      date: row.date, net: row.net, base: row.base, stress: row.stress, ic: null, n: null, asof: row.date,
      selected: false, trainIc: null, pAdjusted: null,
    })));
    return [...factors, ...strategies];
  }, [data]);
  const matrixConfig = useMemo(() => ({plugin:"Datagrid", group_by:["kind","venue"], settings:true}), []);
  const [revision,retry] = useState(0);
  const [error,setError] = useState("");
  useEffect(()=>{
    const controller = new AbortController();
    const timer = window.setTimeout(()=>{controller.abort();setError("研究数据读取超时");},30000);
    setError("");
    fetch("/api/v1/factor-lab",{signal:controller.signal}).then(async res=>{
      if (!res.ok) throw Error("研究数据暂不可用（"+res.status+"）");
      const value = await res.json();
      if (!Object.keys(sections).every(k=>Array.isArray(value?.[k]))) throw Error("研究结果格式不完整");
      if (!controller.signal.aborted) setData(value);
    }).catch(err=>{if (!controller.signal.aborted) setError(String(err));}).finally(()=>clearTimeout(timer));
    return ()=>{clearTimeout(timer);controller.abort();};
  },[revision]);
  return <main className="overview-page factor-lab">
    <div className="page-heading"><div><p className="eyebrow">FACTOR RESEARCH</p><h1>因子研究室</h1>
      <p>检索策略、因子和开源项目。可多选后按已有收益、回撤或 IC 排序对照。模拟结果仅供研究，不会触发交易。</p></div></div>
    {error ? <p role="alert">{error} <button onClick={()=>retry(x=>x+1)}>重试</button></p> :
      !data ? <p role="status">正在读取研究数据…</p> : <>
        <div className="fl-flex fl-head"><div className="fl-segment">
          {(Object.keys(sections) as Section[]).map(k=><button key={k} aria-pressed={section===k} onClick={()=>setSection(k)}>
            {sections[k]} <span>{data[k].length}</span></button>)}
          <button aria-pressed={section==="focus"} onClick={()=>setSection("focus")}>
            重点跟踪 <span>{data.focus?.items?.length ?? 0}</span></button>
          <button aria-pressed={section==="matrix"} onClick={()=>setSection("matrix")}>
            矩阵透视 <span>{matrixRows.length}</span></button>
        </div></div>
        {!!data.notes?.length && <details className="fl-notes"><summary>数据范围与研究限制</summary>
          <ul>{data.notes.map((n,i)=><li key={i}>{n}</li>)}</ul></details>}
        {section==="focus" ? <FocusPanel snapshot={data.focus}/> :
          section==="matrix" ? <Suspense fallback={<p role="status">正在加载透视组件…</p>}>
            <PerspectiveBoard rows={matrixRows} title="因子与策略矩阵" config={matrixConfig} />
          </Suspense> :
          <Catalog key={section} data={data} section={section}/>}
      </>}
  </main>;
}
