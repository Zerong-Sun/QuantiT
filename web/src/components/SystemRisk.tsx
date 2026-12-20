import { useEffect, useMemo, useState } from "react";
import { assertJsonResponse } from "../jsonResponse";
import "./equityRisk.css";
import "./systemRisk.css";

const endpoint = "/api/v1/system-risk";
const views = {risk:"仓位与预警", politics:"选举与半年窗口", events:"跨市场事件", factors:"宏观预测检验"};
const stages = {validation:"验证期",test:"复核期"};
const groups: Record<string,string> = {D:"民主党新获两院",R:"共和党新获两院",other:"其他国会开届",election:"总统选举",toD:"总统换为民主党",toR:"总统换为共和党"};
const markets: Record<string,string> = {sp:"标普 500", vx:"VX 期货",oil:"WTI 报价"};
type View = keyof typeof views;
type Period = keyof typeof stages;
type Daily = {date:string;signal:string;cpDate:string;pressure:boolean;alarmP:number;reboundP:number;breadth:number;
  spread:number;impactRatio:number;stockBond:number;stockEnergy:number;budget:number;budgetWeight:number;budgetDD:number;full:number;fullDD:number};
type Metric = {annual:number;drawdown:number;stressAnnual:number;exposure:number;turnover:number;
  delayDrawdown:number;matchedAnnual:number;trough:string;concentration:{stock:number;group:number;static:number;avgGroup:number}};
type Score = {n:number;positive:number;alerts:number;hits:number;base:number;brier:number;auc:number};
type Stage = {start:string;end:string;daily:Daily[];months:number;equal:number;metrics:Record<string,Metric>;
  scores:{alarm:Score;rebound:Score};events:{year:number;trough:string}[]};
type Shift = {value:number;entry:string;exit:string}|null;
type Context = {asof:string;pmi:number|null;china:number|null;geo:number|null;hormuz:number|null;mandeb:number|null;suez:number|null;pmiDate:string|null;chinaDate:string|null;geoDate:string|null;hormuzDate:string|null};
type EventRow = {context: Context|null;date:string;effective:string;category:string;title:string;source:string;sp:Shift;vx:Shift;oil:Shift};
type WindowRow = {date:string;cohort:string;before:number;after:number;change:number;bothFlipped?:boolean;end:string;source:string};
type Analysis = {version:string;models:Record<string,string>;stages:Record<Period, Stage>;
  proxy:Record<string,Metric>;passed:boolean;gates:{title:string;passed:boolean;detail:string}[];
  events:{cases:EventRow[];politics:{rows:WindowRow[];groups:Record<string,{count:number;up:number;difference:number;change:number}>};
    tests:{market:string;family:string;stage:string;n:number;start:string;end:string;interval:number[];base:number;added:number}[]}};
const pct=(n:number)=> (100*n).toFixed(2)+"%";
const signed=(n:number)=> (n>0?"+":"")+n.toFixed(2);
const download=(key:string,title:string)=><a download href={endpoint+"/"+key+".csv"}>{title} ↓</a>;

function Replay({s}:{s:Stage}) {
  const rows=s.daily;
  const [i,move]=useState(()=>Math.max(0,rows.findIndex(p=>p.date===s.metrics.full.trough)));
  const point=rows[i], at=(day:string)=>{const index=rows.findIndex(p=>p.date>=day);if(index>=0 && day) move(index);};
  const bands=useMemo(()=>[
    {title:"预警概率",a:"alarmP",b:null,high:1,low:0},
    {title:"股票仓位",a:"budgetWeight",b:null,high:1,low:0},
    {title:"扣费净值",a:"budget",b:"full",high:Math.ceil(10*Math.max(...rows.flatMap(p=>[p.full,p.budget])))/10,low:Math.floor(10*Math.min(...rows.flatMap(p=>[p.full,p.budget])))/10},
    {title:"日度回撤",a:"budgetDD",b:"fullDD",high:0,low:Math.floor(10*Math.min(...rows.flatMap(p=>[p.fullDD,p.budgetDD])))/10},
  ].map(item=>{
    const path=(key:string)=>rows.map((p,j)=>(j?"L":"M")+(j*1000/(rows.length-1)).toFixed(2)+","+
      (100*(item.high-Number(p[key as keyof Daily]))/(item.high-item.low)).toFixed(2)).join("");
    return {...item,main:path(item.a),other:item.b && path(item.b)};
  }),[rows]);
  return <div className="er-replay">
    <div>
      <div className="er-legend"><span className="er-primary">完整预算</span><span className="er-full">满仓净值及回撤</span></div>
      <div className="er-chart" onPointerMove={e=>{const box=e.currentTarget.getBoundingClientRect();
        move(Math.max(0,Math.min(rows.length-1,Math.round((rows.length-1)*(e.clientX-box.left)/box.width))));}}>
        {bands.map(b=><div className="er-band" key={b.a}>
          <div className="er-band-head"><b>{b.title}</b>{b.a==="budget"?point.budget.toFixed(3):pct(Number(point[b.a as keyof Daily]))}</div>
          <div className="er-lines"><div className="er-axis"><span>{b.a==="budget"?b.high.toFixed(1):Math.round(b.high*100)+"%"}</span><span>{b.a==="budget"?b.low.toFixed(1):Math.round(b.low*100)+"%"}</span></div>
            <svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true">
              {b.other && <path d={b.other} fill="none" stroke="#687fab" strokeWidth="1.4" vectorEffect="non-scaling-stroke"/>}
              <path d={b.main} fill="none" stroke="#087253" strokeWidth="1.7" vectorEffect="non-scaling-stroke"/>
            </svg>
          </div></div>)}
        <time className="er-date">{point.date}</time><i className="er-guide" style={{left:(100*i/(rows.length-1))+"%"}}/>
        <input aria-label="回放进度" type="range" min={0} max={rows.length-1} value={i} onChange={e=>move(+e.target.value)}/>
        <div className="er-ticks"><span>{s.start}</span><span>{s.end}</span></div>
      </div>
      <div className="er-jumps">{s.events.map(e=><button key={e.year} onClick={()=>at(e.trough)}>{e.year} 年内满仓谷底</button>)}
        <button onClick={()=>move(rows.length-1)}>末日平仓</button></div>
    </div>
    <div className="er-inspector">
      <div className="fl-flex"><strong>成交与估值日</strong><input aria-label="回放日" type="date" value={point.date} min={s.start} max={s.end} onChange={e=>at(e.target.value)}/></div>
      <p>{point.signal} 收盘后计算</p>
      <dl className="sr-info">{[
        ["预警概率",pct(point.alarmP)],["恢复概率",point.pressure?pct(point.reboundP):"非压力期"],
        ["行业在 50 日线上",Math.round(point.breadth*9)+" / 9"],["短期信用利差",point.spread.toFixed(0)+" 基点"],
        ["成交冲击相对 63 日",point.impactRatio.toFixed(2)+" 倍"],["股债相关性",point.stockBond.toFixed(2)],
        ["股票与能源相关性",point.stockEnergy.toFixed(2)],["开盘股票仓位",pct(point.budgetWeight)],
        ["组合净值",point.budget.toFixed(3)],["满仓净值",point.full.toFixed(3)],
      ].map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
      <small>利差取 {point.cpDate} 同期限商业票据报价。回撤按每日收盘及末日开盘计，未计盘中最低点。</small>
    </div>
  </div>;
}

function Risk({data:r,period}:{data:Analysis;period:Period}) {
  const s=r.stages[period], m=s.metrics.budget;
  return <>
    <section className="fl-detail">
      <div className="fl-flex"><h2>三层预算与原满仓组合</h2><small>{s.start} 至 {s.end} · {s.months} 个月</small></div>
      <dl className="fl-stats">{(["annual","drawdown","exposure","stressAnnual"] as const).map((k,i)=>
        <div key={k}><dt>{["扣费年化","最大回撤","平均股票仓位","双费年化"][i]}</dt><dd>{pct(m[k])}</dd><small>满仓 {pct(s.metrics.full[k])}</small></div>)}</dl>
      <Replay key={period} s={s}/>
    </section>
    <section className="fl-detail">
      <div className="fl-flex"><h2>逐层比较</h2>{download("weights","下载逐月权重")}</div>
      <table className="er-matrix"><thead><tr><th>方案</th>{["净年化","最大回撤","平均仓位","延迟回撤","换手倍数","最高风险组权重","最高单股权重"].map(k=><th key={k}>{k}</th>)}</tr></thead>
        <tbody>{Object.entries(r.models).map(([key,name])=>{const z=s.metrics[key];return <tr key={key} className={key==="budget"?"er-current":""}>
          <td>{name}</td><td data-col="净年化">{pct(z.annual)}</td><td data-col="最大回撤">{pct(z.drawdown)}</td>
          <td data-col="平均仓位">{pct(z.exposure)}</td><td data-col="延迟回撤">{pct(z.delayDrawdown)}</td>
          <td data-col="换手倍数">{z.turnover.toFixed(2)}</td><td data-col="最高风险组权重">{pct(z.concentration.group)}</td>
          <td data-col="最高单股权重">{pct(z.concentration.stock)}</td></tr>;})}</tbody></table>
      <p>保持原名单，按 126 日剔除市场后的收益相关性匹配九个行业 ETF。月初组别上限为 18%，单股 1.6%。预警达到 15% 时收至 16% 和 1.4%。表中上限基于调仓时的股票预算，月内可漂移。</p>
      <p>以静态行业标签事后核对，各月最大行业权重均值由 {pct(s.metrics.full.concentration.static)} 变为 {pct(m.concentration.static)}。按本期平均仓位持有原组合，净年化为 {pct(m.matchedAnnual)}。</p>
    </section>
    <div className="er-analysis">
      <section className="fl-detail"><h2>两个独立模型</h2>
        {(["alarm","rebound"] as const).map(k=>{const z=s.scores[k];return <div key={k}>
          <h3>{k==="alarm"?"提前预警 · 未来 10 日":"恢复仓位 · 未来 20 日"}</h3>
          <p>{k==="alarm"?"从次日开盘到最低收盘跌幅至少 4%。":"压力期内，次开至第 20 日上涨，期间收盘损失不超过 5%。"}</p>
          <p>{z.n} 个完整窗口，实际符合 {z.positive} 个。模型达到{k==="alarm"?" 15% 预警":" 60% 恢复"}阈值 {z.alerts} 次，命中 {z.hits} 次。</p>
          <strong>概率均方误差 {z.brier.toFixed(4)}，价格对照 {z.base.toFixed(4)}</strong>
        </div>;})}
        <p className="fl-caption">误差越低越好。窗口重叠。恢复概率满足条件后还需预警低于 15% 且站上 10 日均线。</p>
      </section>
      <section className="fl-detail"><h2>预设验收 · {r.gates.filter(g=>g.passed).length}/{r.gates.length} 项通过</h2>
        <ul>{r.gates.map(g=><li key={g.title}><b className={g.passed?"er-primary":"er-fail"}>{g.passed?"通过":"未过"}</b><span>{g.title}<small>{g.detail}</small></span></li>)}</ul>
        <p className="er-warning">早期只交易 SPY 和现金。2007 年 7 月至 2019 年 12 月，预警规则回撤 {pct(r.proxy.alert.drawdown)}，加入恢复模型后为 {pct(r.proxy.restore.drawdown)}。</p>
      </section>
    </div>
  </>;
}

function Politics({data}:{data:Analysis}) {
  const [tag,set]=useState("D");
  const study=data.events.politics, selected=study.rows.filter(r=>r.cohort===tag);
  return <section className="fl-detail">
    <div className="fl-flex"><h2>两院换党后，半年内波动会上升吗？</h2>{download("politics","下载半年窗口")}</div>
    <p>1959 年起逐届对比国会控制权。民主党新获两院 {study.groups.D.count} 次，其中 {study.groups.D.up} 次波动上升。两院同时从共和党转为民主党仅 {study.rows.filter(r=>r.cohort==="D"&&r.bothFlipped).length} 次。</p>
    <p className="er-warning">事件太少，不能据此判断政策方向或机械减仓。2021 年从 1 月 20 日开始，参议院平票由副总统打破。总统选举、就任和具体政策分开计时。</p>
    <div className="sr-tabs">{Object.entries(groups).map(([k,n])=><button key={k} aria-pressed={k===tag} onClick={()=>set(k)}>{n} · {study.groups[k].count}</button>)}</div>
    <h3>{groups[tag]} · {study.groups[tag].up}/{selected.length} 次波动上升</h3>
    <p>逐次计算后半年与前半年年化波动率之差，中位数 {signed(100*study.groups[tag].difference)} 个百分点。同期后半年价格涨跌幅中位数 {pct(study.groups[tag].change)}。</p>
    <table className="er-matrix" aria-label="政治事件窗口"><thead><tr><th>事件日期 · 来源</th><th>前半年波动</th><th>后半年波动</th><th>变化（百分点）</th><th>后半年涨跌幅</th><th>末次估值日</th></tr></thead>
      <tbody>{selected.map(t=><tr key={t.date}><td><a href={t.source} target="_blank" rel="noreferrer">{t.date} ↗</a> {t.bothFlipped?"两院同时翻转":""}</td>
        <td data-col="前半年波动">{pct(t.before)}</td><td data-col="后半年波动">{pct(t.after)}</td>
        <td data-col="变化（百分点）">{signed((t.after-t.before)*100)}</td><td data-col="后半年涨跌">{pct(t.change)}</td><td data-col="末次估值">{t.end}</td></tr>)}</tbody></table>
    <p className="fl-caption">标普 500 价格指数，取事件前后各六个日历月，不计事件日收益。用实际交易日日收益标准差乘 √252。多个窗口可能重叠。其他国会开届包括格局延续和两院分治。</p>
  </section>;
}

function Before({row}:{row:EventRow}) {
  const c=row.context;
  if(!c) return <p>该事件早于本地宏观特征样本。</p>;
  const item=(name:string,n:number|null,day:string|null,ratio=false)=><div><dt>{name}</dt>
    <dd>{n==null?"—":ratio?pct(n):n.toFixed(2)}</dd><small>{day??"未纳入"}</small></div>;
  return <div className="sr-before">
    <strong>{row.title} · 事件前最近观察日 {c.asof}</strong>
    <dl className="sr-info">
      {item("中国制造业 PMI",c.pmi,c.pmiDate)}{item("FXI 近 20 日",c.china,c.chinaDate,true)}
      {item("全球地缘风险均值",c.geo,c.geoDate)}{item("霍尔木兹油轮",c.hormuz,c.hormuzDate,true)}
      {item("曼德海峡油轮",c.mandeb,c.hormuzDate,true)}{item("苏伊士油轮",c.suez,c.hormuzDate,true)}
    </dl>
    <small>日期为输入观察日。油轮数比较前 14 日与再往前 56 日的日均通行量，加入平滑项。PMI 延后 15 天，地缘和航运延后 14 天。历史修订可能影响结果。</small>
  </div>;
}

function Cases({rows}:{rows:EventRow[]}) {
  const [filter,set]=useState("全部");
  const [detail,expand]=useState<EventRow|null>(null);
  const available=rows.filter(t=>filter==="全部"||t.category===filter).reverse();
  const active=detail??available[0];
  const marketsCell=(s:Shift,label:string,relative=false)=><td data-col={label}>{s?<>{relative?pct(s.value):signed(s.value)}<small>{s.entry} 至 {s.exit}</small></>:"无完整窗口"}</td>;
  return <section className="fl-detail">
    <div className="fl-flex"><h2>事件之后的五个交易日</h2>{download("cases","下载事件账本")}</div>
    <p>从事件后第一个交易日收盘或结算起算，跳过最初反应。VX 逐日按原合约结算差累加。WTI 连续报价可能含换月跳差，两项均不能直接视为策略损益。</p>
    <div className="sr-tabs">{["全部",...new Set(rows.map(r=>r.category))].map(k=><button key={k} aria-pressed={k===filter} onClick={()=>{set(k);expand(null);}}>{k}</button>)}</div>
    <label className="sr-select">事件前的宏观数据<select aria-label="事件前的宏观数据" value={available.indexOf(active)} onChange={e=>expand(available[+e.target.value])}>
      {available.map((t,i)=><option key={t.date+t.title} value={i}>{t.date} · {t.title}</option>)}</select></label>
    <Before row={active}/>
    <table className="er-matrix sr-cases" aria-label="跨市场事件"><thead><tr><th>日期 · 来源</th><th>事件与实施期</th><th>标普 500</th><th>VX 点数</th><th>WTI 美元/桶</th></tr></thead>
      <tbody>{available.map(t=>
        <tr key={t.date+t.title} className={t===active?"er-current":""}><td><a href={t.source} target="_blank" rel="noreferrer">{t.date} ↗</a><small>{t.category}</small></td>
          <td data-col="事件">{t.title}<small>{t.effective}</small></td>{marketsCell(t.sp,"标普 500",true)}{marketsCell(t.vx,"VX 点数")}{marketsCell(t.oil,"WTI 美元/桶")}</tr>)}</tbody></table>
    <p>公司预算、地缘冲突与政策为人工选取的历史案例。同日公告共用市场窗口，规划不代表实际产量，不参与下单。</p>
  </section>;
}

function Factors({data,period}:{data:Analysis;period:Period}) {
  return <section className="fl-detail">
    <div className="fl-flex"><h2>宏观信息能否提高大幅波动预警准确度？</h2>{download("macroScores","下载逐日预测")}</div>
    <p>先只用本市场价格，再加入中国制造业 PMI、FXI 近 20 日走势与全球地缘风险指数。航运实验另在这组宏观特征上加入三条航道的油轮通行变化。</p>
    <p>逐日预测下一交易日收盘至五个交易日后，绝对变动是否达到标普 2%、VX 2 点或 WTI 每桶 3 美元。误差为概率均方误差，改善值越高越好。</p>
    <table className="er-matrix"><thead><tr><th>市场和新增信息</th><th>预测信号</th><th>窗口数</th><th>加入前</th><th>加入后</th><th>改善</th><th>改善的 95% 区间</th></tr></thead>
      <tbody>{data.events.tests.filter(t=>t.stage===period).map(z=><tr key={z.market+z.family}>
        <td>{markets[z.market]} · {z.family==="shipping"?"航运":"宏观"}</td><td data-col="信号日期">{z.start} 至 {z.end}</td><td data-col="窗口">{z.n}</td>
        <td data-col="加入前">{z.base.toFixed(5)}</td><td data-col="加入后">{z.added.toFixed(5)}</td><td data-col="改善">{(z.base-z.added).toFixed(5)}</td>
        <td data-col="改善的 95% 区间">{z.interval.map(n=>n.toFixed(5)).join(" 至 ")}</td></tr>)}</tbody></table>
    <p className="er-warning">区间覆盖零时，数据尚不能确认有稳定改善。以 21 个交易日为一块循环重采样 3,000 次。模型每年重训，未校正多次试验。</p>
    <p>PMI 延后 15 天，全球地缘风险指数和油轮数据延后 14 天。霍尔木兹、曼德海峡和苏伊士运河比较近两周与此前八周日均油轮数。IMF 平台于 2023 年 11 月公开，航运从 2025 年起才计分。资料可能修订。</p>
  </section>;
}

function Study({r}:{r:Analysis}) {
  const query=new URLSearchParams(location.search);
  const [view,show]=useState<View>((Object.keys(views) as View[]).find(k=>k===query.get("view"))??"risk");
  const [period,select]=useState<Period>(query.get("stage")==="validation"?"validation":"test");
  function choose(v:View,p:Period) {
    show(v);select(p);
    const url=new URL(location.href);
    url.searchParams.set("view",v);url.searchParams.set("stage",p);history.replaceState(history.state,"",url);
  }
  return <main className="overview-page factor-lab er sr-study">
    <header className="page-heading"><div><h1>系统风险与宏观事件</h1><p>第五轮研究 · 固定美股名单，比较预警、回补和风险预算。未改动账户。</p></div>
      <div className="fl-flex"><a href="/equity-risk">第四轮仓位</a>{download("ledger","下载逐日账本")}</div></header>
    <div className="fl-flex"><div className="sr-tabs">{(Object.keys(views) as View[]).map(k=><button key={k} aria-pressed={view===k} onClick={()=>choose(k,period)}>{views[k]}</button>)}</div>
      {(view==="risk"||view==="factors")&&<div className="fl-segment">{(Object.keys(stages) as Period[]).map(k=><button key={k} aria-pressed={period===k} onClick={()=>choose(view,k)}>{stages[k]}</button>)}</div>}</div>
    {view==="politics"?<Politics data={r}/>:view==="events"?<Cases rows={r.events.cases}/>:view==="factors"?<Factors data={r} period={period}/>:<Risk data={r} period={period}/>}
    <footer className="fl-flex"><span>历史复核 · {r.version} · {r.passed?"研究门槛通过":"未达到升级条件"}</span><span>历史成员覆盖约 81%，复核样本曾用于前轮研究。</span></footer>
  </main>;
}

export function SystemRisk(){
  const [report,set]=useState<Analysis>();
  const [attempt,retry]=useState(0);
  const [error,fail]=useState("");
  useEffect(()=>{
    const controller=new AbortController();
    let active=true;
    const timer=setTimeout(()=>controller.abort(),30000);
    fail("");
    async function load(){
      const res=await fetch(endpoint,{signal:controller.signal,cache:"no-store"});
      const raw=await res.text();
      assertJsonResponse(res.headers.get("content-type"),raw);
      const d=JSON.parse(raw) as Analysis;
      if(!res.ok || !d.version || !d.gates.length || d.passed!==d.gates.every(g=>g.passed)
        || !d.events.cases.length || !d.events.politics.groups.D || !d.events.tests.length
        || ![d.stages.validation,d.stages.test].every(s=>s.metrics.budget && s.daily.length>1
          && s.daily.every(p=>p.signal<p.date && p.cpDate<p.signal && Number.isFinite(p.budget))))
        throw new Error("第五轮快照不可用");
      if(active) set(d);
    }
    void load().catch(()=>{if(active) fail("未能读取完整的研究结果。");}).finally(()=>clearTimeout(timer));
    return ()=>{active=false;controller.abort();clearTimeout(timer);};
  },[attempt]);
  if(report) return <Study r={report}/>;
  return <main className="overview-page">{error?<div role="alert">{error} <button onClick={()=>retry(attempt+1)}>重试</button></div>:<p>正在读取系统风险研究…</p>}</main>;
}
