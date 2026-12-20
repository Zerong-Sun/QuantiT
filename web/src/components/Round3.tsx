import { useEffect, useState } from "react";
import { assertJsonResponse } from "../jsonResponse";
import { Plot } from "./FactorLab";
import "./round3.css";

const markets = { equity: "美股", futures: "VX 期货" };
const periods = { validation: "验证期", test: "复核期" };
const roles = { candidate: "候选", control: "原策略对照", ablation: "消融对照" };
type Market = keyof typeof markets;
type Period = keyof typeof periods;
type Stage = {
  annual: number; base: number; drawdown: number; stress: number; stressBase: number;
  trimmed: number; low: number; high: number; turnover: number; n: number;
  series: {date: string; nav: number; base: number; stress: number; stressBase: number}[];
  daily?: {drawdown:number; baseDrawdown:number; trough:string; series:{date:string; nav:number; base:number}[]};
  years: {year: number; net: number; base: number}[];
};
type Model = {
  key: string; title: string; description: string; role: keyof typeof roles;
  validation: Stage; test: Stage;
  checks: {label: string; passed: boolean}[]; passed: boolean;
};
type Study = {
  kind: Market; winner: string; benchmark: string; note: string;
  models: Model[];
  factors: {key: string; title: string; validation: number; test: number}[];
  folds: {year: number; cutoff: string; last: string; n: number}[];
};
type Snapshot = { built: string; version: string; markets: Record<Market, Study> };

const pct = (n: number) => (n*100).toFixed(2)+"%";
const pp = (n: number) => (n*100).toFixed(2)+" 个百分点";
const score = (m: Model) => m.validation.annual + .5*m.validation.drawdown;
const role = (m: Model, s: Study) => m.key === s.winner ? "验证入选" : roles[m.role];
const endpoint = "/api/v1/round3";

function validStage(s: Stage) {
  return s?.n > 0 && [s.annual, s.base, s.drawdown, s.stress, s.stressBase, s.trimmed,
    s.low, s.high, s.turnover].every(Number.isFinite)
    && Array.isArray(s.series) && s.series.length > 1 && s.series.every(p =>
      p.date && [p.nav, p.base, p.stress, p.stressBase].every(Number.isFinite))
    && Array.isArray(s.years) && s.years.every(y => [y.year, y.net, y.base].every(Number.isFinite));
}

function validate(data: Snapshot) {
  for (const kind of ["equity","futures"] as const) {
    const s = data.markets?.[kind];
    if (s?.kind !== kind || !Array.isArray(s.models)
        || !s.models.some(m => m.key === s.winner && m.role === "candidate" && m.checks?.length)
        || !s.models.every(m => m.title && m.key && m.role in roles && validStage(m.validation)
          && validStage(m.test) && typeof m.passed === "boolean" && Array.isArray(m.checks)
          && m.checks.every(c => c.label && typeof c.passed === "boolean"))
        || !Array.isArray(s.factors) || !s.factors.every(f => [f.validation, f.test].every(Number.isFinite))
        || !Array.isArray(s.folds) || !s.folds.every(f => f.last < f.cutoff && f.n > 0)) {
      throw new Error(markets[kind]+"验收快照不完整，请检查本机训练结果。");
    }
  }
  return data;
}

function Verdict({study, winner, showWinner}: {study:Study; winner: Model; showWinner?: () => void}) {
  const failed = winner.checks.filter(c => !c.passed);
  return <aside className="fl-detail r3-verdict" aria-label="入选方案验收">
    <div className="fl-flex">
      <span>验证期入选方案</span>
      <span className={winner.passed ? "fl-tag" : "r3-warn"}>{winner.passed ? "通过历史门槛" : "未通过验收"}</span>
    </div>
    <h2>{winner.title}</h2>
    <p>{winner.checks.length} 项门槛中，{winner.checks.length-failed.length} 项通过{failed.length > 0 && "，"+failed.length+" 项未通过"}。</p>
    <ul>{[...failed,...winner.checks.filter(c => c.passed)].map((c,i) =>
      <li key={i}><strong className={c.passed ? "r3-ok" : "r3-no"}>{c.passed ? "通过" : "未过"}</strong>
        <span>{c.label}</span></li>)}</ul>
    {showWinner && <button onClick={showWinner}>查看入选方案的复核曲线</button>}
    <p className="fl-caption r3-protocol">{study.kind === "equity" ?
      "每月持有前 20% 的股票，等权分配，单边费用 0.10%。回撤按持有期末净值计算。" :
      "每次最多空一张 VX，换月平旧开新各计一边。回撤按每日结算净值计算。"}盘中损失可能更大。</p>
  </aside>;
}

function Returns({stage, unit}: {stage: Stage; unit: string}) {
  return <details>
    <summary>按入场年查看收益 · {stage.years.length} 年中 {stage.years.filter(y=>y.net>y.base).length} 年跑赢基准</summary>
    <div className="fl-table">
      <table><thead><tr><th>年份</th><th>扣费收益</th><th>基准</th><th>收益差</th></tr></thead>
        <tbody>{stage.years.map(y => <tr key={y.year}>
          <td>{y.year}</td><td>{pct(y.net)}</td><td>{pct(y.base)}</td><td>{pct(y.net-y.base)}</td>
        </tr>)}</tbody>
      </table>
    </div>
    <p className="fl-caption">仅统计本阶段内已结束的{unit}，末年可能不足一年。</p>
  </details>;
}

function Performance({model, study, period, choose}: {
  model: Model; study: Study; period: Period; choose: (key: string, period: Period) => void;
}) {
  const [view, change] = useState("净值");
  const stage = model[period];
  const unit = study.kind === "equity" ? "持有月" : "结算区间";
  const stress = view === "双倍成本";
  const daily = view === "日度回撤" ? stage.daily : undefined;
  const drawdown = view === "回撤" || !!daily;
  let peak = 1, basePeak = 1, stressPeak = 1, stressDrawdown = 0;
  const series = daily ? daily.series.map(p => {
    peak = Math.max(peak, p.nav);
    basePeak = Math.max(basePeak, p.base);
    return {date: p.date, v: p.nav / peak - 1, b: p.base / basePeak - 1};
  }) : stage.series.map(p => {
    peak = Math.max(peak,p.nav);
    basePeak = Math.max(basePeak,p.base);
    stressPeak = Math.max(stressPeak,p.stress);
    stressDrawdown = Math.min(stressDrawdown,p.stress / stressPeak - 1);
    return {
      date: p.date,
      v: stress ? p.stress : drawdown ? p.nav / peak - 1 : p.nav,
      b: stress ? p.stressBase : drawdown ? p.base / basePeak - 1 : p.base,
    };
  });
  const annual = stress ? stage.stress : stage.annual;
  const base = stress ? stage.stressBase : stage.base;
  return <section className="fl-detail r3-performance" aria-label="方案表现">
    <div className="fl-flex r3-switch">
      <label>查看方案
        <select value={model.key} onChange={e => choose(e.target.value,period)}>
          {study.models.map(m => <option key={m.key} value={m.key}>{m.title} · {role(m,study)}</option>)}
        </select>
      </label>
      <div className="fl-segment">{(["validation","test"] as const).map(k =>
        <button key={k} aria-pressed={k===period} onClick={()=>choose(model.key,k)}>{periods[k]}</button>)}</div>
    </div>
    <p>{model.description}</p>
    <dl className="fl-stats">
      <div><dt>{stress ? "双倍成本年化" : "扣费年化"}</dt><dd>{pct(annual)}</dd></div>
      <div><dt>{stress ? "基准双倍成本年化" : "基准年化"}</dt><dd>{pct(base)}</dd></div>
      <div><dt>年化收益差</dt><dd className={annual < base ? "r3-no" : "r3-ok"}>{pct(annual-base)}</dd></div>
      <div><dt>{study.kind==="equity" ? daily ? "日度" : "月度" : ""}最大回撤</dt><dd>{pct(stress ? stressDrawdown : daily?.drawdown ?? stage.drawdown)}</dd></div>
    </dl>
    <div className="fl-flex r3-controls">
      <span>{series[0].date} 至 {series[series.length-1].date} · {stage.n} 个{unit}</span>
      <div className="fl-segment">{["净值","回撤",...(stage.daily ? ["日度回撤"] : []),"双倍成本"].map(v =>
        <button key={v} aria-pressed={view===v} onClick={() => change(v)}>{v}</button>)}</div>
    </div>
    <Plot key={model.key+period+view} data={series} title={stress ? "双倍成本净值" : "策略"+view}
      reference={study.benchmark} format={drawdown ? pct : n => n.toFixed(3)} />
    <p className="fl-caption">{stress ? "策略和基准均按双倍费用重算。" :
      drawdown ? "两条曲线分别按各自的历史最高净值计算回撤。" : "每段从空仓开始，初始净值为 1。"}
      {study.kind === "equity" ? "累计双边换手 "+pct(stage.turnover) : "累计交易 "+stage.turnover+" 张次"}。</p>
    {stage.daily && !stress && <p className="fl-caption">按每日收盘及段末平仓估值，最大回撤为
      <strong> {pct(stage.daily.drawdown)} </strong>（{stage.daily.trough}），基准为 {pct(stage.daily.baseDrawdown)}。
      验收沿用预先约定的月度回撤。</p>}
    <p className="r3-robust">按原成本剔除相对表现最好的三个{unit}后，策略与基准的年化收益差为 <b>{pp(stage.trimmed)}</b>。
      主动收益算术均值年化的 95% 区块重采样区间为 {pct(stage.low)} 至 {pct(stage.high)}。
      {stage.low <= 0 && stage.high >= 0 && "区间包含零，无法确认稳定超额。"}</p>
    <Returns stage={stage} unit={unit}/>
  </section>;
}

function Compare({study, current, select}: {study: Study; current: string; select: (key:string) => void}) {
  const winner = study.models.find(m => m.key===study.winner)!;
  const controls = study.models.filter(m => m.role !== "candidate");
  const columns = ["验证年化","验证回撤","验证得分","复核年化","复核回撤","复核双倍成本年化"];
  return <section className="fl-detail" aria-label="候选与对照">
    <h2>候选与对照</h2>
    <p>候选按验证期净年化减去最大回撤幅度的一半评分，最高分入选。对照不参与选型，复核结果不改变入选项。点击名称查看曲线。</p>
    <div className="fl-table r3-matrix">
      <table><thead><tr><th>方案</th>{columns.map(c => <th key={c}>{c}</th>)}</tr></thead>
        <tbody>{study.models.map(m => <tr key={m.key} className={current===m.key?"r3-active":undefined}>
          <td><button aria-pressed={current===m.key} onClick={() => select(m.key)}>{m.title}</button>
            <small>{role(m,study)}</small></td>
          {[m.validation.annual,m.validation.drawdown,m.role==="candidate" ? score(m) : null,
            m.test.annual,m.test.drawdown,m.test.stress].map((v,i) =>
              <td key={i} data-column={columns[i]}>{v===null ? "—" : pct(v)}</td>)}
        </tr>)}</tbody>
      </table>
    </div>
    <p className="r3-robust">「{winner.title}」复核净年化{controls.map(m => {
      const delta = winner.test.annual - m.test.annual;
      return "与「"+m.title+"」相比"+(Math.abs(delta)<.00005 ? "相差不到 0.01 个百分点" :
        (delta<0 ? "低 " : "高 ")+pp(Math.abs(delta)));
    }).join("，")}。</p>
  </section>;
}

function Diagnostics({study}: {study: Study}) {
  return <section className="fl-detail" aria-label="因子与训练">
    <div className="r3-grid">
      <div>
        <h2>新增因子 IC</h2>
        <p>{study.kind==="equity" ? "每月计算因子与下个持有月收益的截面秩相关，再跨月取均值。" :
          "按各段内已结算的样本，计算因子与未来十个结算区间空单毛利的时间序列秩相关。"}正负号按因子原值计算。</p>
        <div className="fl-table r3-factors">
          <table><thead><tr><th>因子</th><th>验证 IC</th><th>复核 IC</th></tr></thead>
            <tbody>{study.factors.map(f => <tr key={f.key}><td>{f.title}</td>
              <td>{f.validation.toFixed(4)}</td><td>{f.test.toFixed(4)}</td></tr>)}</tbody>
          </table>
        </div>
      </div>
      <div>
        <h2>逐年重训</h2>
        <p>每年首个信号前，只用已经结算的标签。两段各自跨年延续持仓。</p>
        <div className="fl-table">
          <table><thead><tr><th>年份</th><th>标签最晚结算</th><th>首个信号</th><th>训练行数</th></tr></thead>
            <tbody>{study.folds.map(f => <tr key={f.year}><td>{f.year}</td><td>{f.last}</td>
              <td>{f.cutoff}</td><td>{f.n.toLocaleString("zh-CN")}</td></tr>)}</tbody>
          </table>
        </div>
      </div>
    </div>
    <p className="fl-caption">{study.note}</p>
  </section>;
}

function Review({report}: {report: Snapshot}) {
  const [params,setParams] = useState(() => new URLSearchParams(location.search));
  const kind = params.get("market")==="futures" ? "futures" : "equity";
  const period = params.get("stage")==="validation" ? "validation" : "test";
  const study = report.markets[kind];
  const winner = study.models.find(m => m.key===study.winner)!;
  const selected = study.models.find(m => m.key===params.get("model")) ?? winner;
  function choose(key: string, stage: Period, market: Market = kind) {
    const next = new URL(location.href);
    next.searchParams.set("market",market);
    next.searchParams.set("model",key);
    next.searchParams.set("stage",stage);
    window.history.replaceState(window.history.state,"",next);
    setParams(next.searchParams);
  }
  return <main className="overview-page factor-lab r3">
    <header className="page-heading">
      <div><h1>第三轮验收</h1><p>沿用前轮历史样本，仅作研究，未接入模拟账户。</p></div>
      <div className="fl-flex">
        <div className="fl-segment">{(["equity","futures"] as const).map(m =>
          <button key={m} aria-pressed={kind===m}
            onClick={() => { if (m!==kind) choose(report.markets[m].winner,"test",m); }}>{markets[m]}</button>)}</div>
        {kind==="equity" && <a href="/equity-risk">美股仓位与风险回放 →</a>}
        <a download href={endpoint+"/"+kind+".csv"}>下载逐期账本 ↓</a>
      </div>
    </header>
    <div className="r3-review" key={kind}>
      <Performance model={selected} study={study} period={period} choose={choose}/>
      <Verdict study={study} winner={winner} showWinner={selected!==winner ? () => choose(winner.key,"test") : undefined}/>
    </div>
    <Compare current={selected.key} study={study} select={key => {
      choose(key,period);
      const picker = document.querySelector<HTMLSelectElement>(".r3-switch select");
      picker?.focus({preventScroll:true});
      picker?.scrollIntoView({block:"start"});
    }}/>
    <Diagnostics study={study}/>
    <footer className="fl-flex">
      <span>版本 {report.version} · 生成于 {new Date(report.built).toLocaleString("zh-CN")}</span>
      <a href="/strategy-paper">查看现有模拟账户 →</a>
    </footer>
  </main>;
}

export function Round3() {
  const [report,setReport] = useState<Snapshot>();
  const [error,setError] = useState("");
  const [attempt,retry] = useState(0);
  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 20000);
    setError("");
    async function read() {
      try {
        const response = await fetch(endpoint,{signal:controller.signal,cache:"no-store"});
        const raw = await response.text();
        assertJsonResponse(response.headers.get("content-type"),raw);
        const data = JSON.parse(raw);
        if (!response.ok) throw new Error(data.detail || "无法读取验收快照");
        if (active) setReport(validate(data));
      } catch (e) {
        if (active) setError(controller.signal.aborted ? "读取超时" : String(e));
      } finally {
        window.clearTimeout(timeout);
      }
    }
    void read();
    return () => { active=false; controller.abort(); window.clearTimeout(timeout); };
  }, [attempt]);
  if (report) return <Review report={report}/>;
  return <main className="overview-page">{error ?
    <div role="alert">{error} <button onClick={() => retry(attempt+1)}>重试</button></div> :
    <p role="status">正在读取第三轮验收结果…</p>}</main>;
}
