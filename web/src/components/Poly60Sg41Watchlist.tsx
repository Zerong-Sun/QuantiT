import { useEffect, useState } from "react";
import { POLY60_SG41_WATCHLIST as pool, type WatchlistRow } from "../data/poly60Sg41Watchlist";
import { WatchPair, savedPairs, storageKey, pairLabel } from "./WatchPair";
import { KLineChart, type OverlaySeries } from "./KLineChart";
import type { Bar } from "../types";

type Row = WatchlistRow & { tags: string[]; sector?:string; cap?:number; date?:string };
type Signal = {
  market: string; symbol: string; asof: string; action: string; action_label: string;
  basis: string; gap_label: string; change?: string; stale?: boolean; bars_source: string; error?: string;
};
type Snapshot = { pool?: {market:string; symbol:string; excess?:number; name?:string; sector?:string; cap?:number; date?:string}[]; skipped?: number; items: Signal[]; running: boolean; batch_size: number; done: number; errors: Record<string, string> };
type Chart = Signal & { interval?:string; count?:number; previous_gap?:string; saved?:boolean; bars: Bar[]; series: OverlaySeries[] };
const presets = {
  poly: { label: "多项式 60/阶2 + 因果 SG 41/阶2", preset: "polyreg_60_2_savgol_41_2" },
  short: { label:"多项式 40/阶2 + 因果 SG 21/阶3", preset:"polyreg_40_2_savgol_21_3" },
  ema: { label: "EMA 8 / 30", preset: "ema_8_30" },
  sma: { label: "SMA 50 / 200", preset: "sma_50_200" },
};
type Method = string;
const markets: Record<string, string> = { cn: "A 股", hk: "港股", us: "美股" };
const rows = new Map<string, Row>();
for (const row of [...pool.cn, ...pool.shortObs] as WatchlistRow[]) {
  const prior = rows.get(row.symbol);
  rows.set(row.symbol, { ...row, confirmExcess: prior?.confirmExcess ?? row.confirmExcess,
    tags: [...(prior?.tags ?? []), row.source === "cn_long_confirm" ? "确认段" : "短样本"] });
}
const pct = (x: number | null) => x == null ? "—" : (100 * x).toFixed(1) + "%";

async function read<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch("/api/v1/watchlist/" + url, init);
  if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail ?? "观察服务返回 " + response.status);
  return response.json();
}

export function Poly60Sg41Watchlist({ disabled, onOpen }: {
  disabled?: boolean; onOpen: (market: string, symbol: string, preset: string, interval: string) => void;
}) {
  const [scope, setScope] = useState("original");
  const trend = scope === "trend";
  const blue = scope === "blue";
  const [custom, setCustom] = useState(savedPairs);
  const methods: Record<string, {label:string; preset:string}> = {...presets};
  for (const key of custom) methods[key] = {label:pairLabel(key),preset:key};
  const [validation, setValidation] = useState("");
  const params = (m:string) => new URLSearchParams({method:m, trend:String(trend), blue:String(blue)});
  const [chosen, choose] = useState<Method[]>(["poly"]);
  const [method, setMethod] = useState<Method>("poly");
  const [results, setResults] = useState<Partial<Record<Method, Snapshot>>>({});
  const snapshot = results[method];
  const [agree, setAgree] = useState(false);
  const running = chosen.some(m => results[m]?.running);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [revision, update] = useState(0);
  const [query, search] = useState("");
  const [market, setMarket] = useState("");
  const [tag, setTag] = useState("");
  const [action, setAction] = useState("");
  const [change, setChange] = useState("");
  const [selected, select] = useState<Row>();
  const [period, setPeriod] = useState("1d");
  const [chart, setChart] = useState<Chart>();
  const [chartError, setChartError] = useState("");
  useEffect(() => {
    const ctrl = new AbortController();
    let timer: number;
    async function poll() {
      let delay = 30000;
      try {
        const pairs = await Promise.all(chosen.map(async m =>
          [m, await read<Snapshot>("snapshot" + (scope === "original" && m === "poly" ? "" : "?" + params(m)), { signal: ctrl.signal })] as const));
        if (ctrl.signal.aborted) return;
        setResults(Object.fromEntries(pairs)); setError("");
        if (pairs.some(([, data]) => data.running)) delay = 4000;
      } catch (e) { if (!ctrl.signal.aborted) setError(String(e)); }
      if (!ctrl.signal.aborted) timer = window.setTimeout(poll, delay);
    }
    void poll();
    return () => { ctrl.abort(); clearTimeout(timer); };
  }, [revision, chosen, scope]);

  async function refresh(failed = false) {
    try {
      await Promise.all((failed ? [method] : chosen).map(m =>
        read("refresh?" + params(m) + "&failed_only=" + failed, { method: "POST" })));
      setNotice(failed ? "已重试当前方法失败项" : "已检查所选方法");
      update(n => n + 1);
    } catch (e) { setError(String(e)); }
  }
  function save(next: string[]) {
    setCustom(next);
    try { localStorage.setItem(storageKey, JSON.stringify(next)); }
    catch { setValidation("浏览器存储不可用，组合只在本次页面中有效"); }
  }
  async function addPair(key: string) {
    setValidation(""); setNotice("");
    if (!methods[key]) {
      if (custom.length >= 8) { setValidation("已保存 8 个自定义组合，请先移除一个"); return; }
      save([...custom, key]);
    }
    choose(prev => prev.includes(key) ? prev : [...prev, key]);
    setMethod(key); select(undefined);
    try {
      await read("refresh?" + params(key), { method:"POST" });
      update(n => n+1);
    } catch (e) { setValidation(String(e)); }
  }
  function removePair(key: string) {
    const next = chosen.filter(m => m !== key);
    if (!next.length) next.push("poly");
    choose(next);
    if (method === key) { setMethod(next[0]); select(undefined); }
    save(custom.filter(m => m !== key));
    setValidation(""); setNotice("");
  }
  const selectedSignal = snapshot?.items.find(s => s.symbol === selected?.symbol);
  useEffect(() => {
    setChart(undefined); setChartError("");
    if (!selected) return;
    const ctrl = new AbortController();
    const refreshChart = () => read<Chart>("chart?" + new URLSearchParams({ market: selected.book, symbol: selected.symbol, method, interval:period }), { signal: ctrl.signal })
      .then(v => { if (!ctrl.signal.aborted) v.error ? setChartError(v.error) : (setChartError(""), setChart(v)); })
      .catch(e => { if (!ctrl.signal.aborted) setChartError(String(e)); });
    void refreshChart();
    const timer = period === "1h" ? window.setInterval(() => { if (!document.hidden) void refreshChart(); }, 60000) : undefined;
    return () => { ctrl.abort(); clearInterval(timer); };
  }, [selected, period, method, selectedSignal?.asof, selectedSignal?.gap_label]);

  const maps = new Map(chosen.map(m => [m, new Map(results[m]?.items.map(s => [s.symbol, s]))]));
  const signals = maps.get(method)!;
  const candidates: Row[] = trend || blue ? (snapshot?.pool ?? []).map(p => ({
    market:p.market, symbol:p.symbol, name:p.name ?? rows.get(p.symbol)?.name ?? p.symbol, book:p.market,
    sector:p.sector, cap:p.cap, date:p.date, tags:[p.sector ?? "确认段"], source:scope, selectionBasis:"2025-07 至 2026-06",
    confirmExcess:p.excess ?? null, confirmRet:null, holdoutRet:null, holdoutExcess:null,
  })) : [...rows.values()];
  const visible = candidates.filter(r => {
    const signal = signals.get(r.symbol);
    const status = snapshot?.errors[r.symbol] ? "error" : signal?.stale ? "stale" : signal?.action ?? "pending";
    if (agree && chosen.length > 1 && !chosen.every(m => {
      const other = maps.get(m)?.get(r.symbol);
      return (status === "buy" || status === "sell") && !results[m]?.errors[r.symbol]
        && other && !other.stale && other.action === status && other.asof === signal?.asof;
    })) return false;
    return (!market || market === r.market) && (!tag || r.tags.includes(tag))
      && (!change || (status !== "error" && status !== "stale" && signal?.change === change))
      && (!action || action === status) && (r.name + r.symbol).toLowerCase().includes(query.trim().toLowerCase());
  });
  return <main className="overview-page watch-page">
    <div className="page-heading"><div><p className="eyebrow">MARKET WATCH</p><h1>趋势线观察股单</h1>
      <p>{methods[method].label} · 差值 ≥ +1.50% 触发买入，≤ −5.00% 触发卖出。仅观察，无自动委托。</p></div>
      <button disabled={running} onClick={() => refresh()}>{running ? "更新中 " + chosen.reduce((n,m) => n+(results[m]?.done ?? 0),0) + "/" + chosen.reduce((n,m) => n+(results[m]?.batch_size ?? 0),0) : "刷新信号"}</button>
    </div>
    <div className="watch-tools">
      <select aria-label="观察范围" value={scope} onChange={e => {
        setScope(e.target.value); setResults({}); setTag(""); select(undefined); setNotice("");
      }}><option value="original">原观察池 · 123 只</option><option value="blue">美港蓝筹 · 51 只</option><option value="trend">三地趋势模拟 · 60 只</option></select>
      <strong>刷新方法</strong>
      {(Object.keys(methods) as Method[]).map(m => <div className="pair-choice" key={m}><label>
        <input type="checkbox" checked={chosen.includes(m)} disabled={chosen.length === 1 && chosen[0] === m}
          onChange={e => {
            const next = e.target.checked ? [...chosen, m] : chosen.filter(x => x !== m);
            choose(next); setMethod(e.target.checked ? m : next.includes(method) ? method : next[0]);
            select(undefined); setNotice("");
          }}/> {methods[m].label}</label>
          {custom.includes(m) && <button className="linkish" aria-label={"移除"+methods[m].label} onClick={() => removePair(m)}>移除</button>}
        </div>)}
      <select aria-label="查看方法" value={method} onChange={e => { setMethod(e.target.value as Method); select(undefined); }}>
        {chosen.map(m => <option key={m} value={m}>{methods[m].label}</option>)}
      </select>
      {chosen.length > 1 && <label><input type="checkbox" checked={agree} onChange={e => setAgree(e.target.checked)}/> 仅同日买卖一致</label>}
    </div>
    <p className="watch-rule">差值 =（{method === "poly" ? "因果 SG 41 − 多项式 60" : method === "short" ? "因果 SG 21 − 多项式 40" : method === "ema" ? "EMA 8 − EMA 30" : method === "sma" ? "SMA 50 − SMA 200" : pairLabel(method).split(" + ").reverse().join(" − ")}）÷ 收盘价。
      {chosen.length > 1 && agree ? "已开启一致筛选。所有勾选方法须在同一收盘日全部触发买入，或全部触发卖出。过期、失败及未触发均排除。" : "按当前查看方法独立判断。勾选多个方法后可开启同日一致筛选。"}
    </p>
    <WatchPair add={addPair} busy={!!running}/>
    {validation && <p role="alert">{validation}</p>}
    {notice && !running && <p role="status">{notice} · {chosen.map(m => methods[m].label + " 复用 " + (results[m]?.skipped ?? 0) + " 只").join(" · ")}</p>}
    {blue ? <p className="hint">美股 24 只 · 港股 27 只。按成熟主营业务人工选取，市值门槛分别为 1,000 亿美元和 1,000 亿港元。剔除机器人主题和资源开采类。市值来自腾讯行情，美股截至 2026-12-14，港股截至 2026-12-15，非实时排名。</p> : trend ? <p className="hint">每个市场 20 只 · 确认超额为原多项式方法在 2025 年 7 月至 2026 年 6 月相对持有该股的收益差。切换方法只影响观察结果。</p> : <p className="hint">固定候选池 · 确认段 {pool.cn.length} 只，短样本 {pool.shortObs.length} 只，合并后 {rows.size} 只。信号按各自最近完整日线计算，变化与前一交易日对比。确认与检验超额仅属于原多项式组合。</p>}
    {error && <p role="alert">{error} <button onClick={() => update(n => n + 1)}>重试读取</button></p>}
    {snapshot && Object.keys(snapshot.errors).length > 0 && <button disabled={snapshot.running} onClick={() => refresh(true)}>重试失败项（{Object.keys(snapshot.errors).length}）</button>}
    {selected && <section className="watch-detail" key={selected.symbol}>
      <div className="watch-tools"><strong>{selected.symbol} · {selected.name}</strong>
        {["us","hk"].includes(selected.market) && <div className="desk-tabs">
          {["1d","1h"].map(id => <button key={id} aria-pressed={period===id} className={period===id ? "active":""}
            onClick={() => setPeriod(id)}>{id==="1h"?"小时线":"日线"}</button>)}
        </div>}
        <button onClick={() => select(undefined)}>关闭图表</button>
        <button disabled={disabled} onClick={() => onOpen(selected.book, selected.symbol, methods[method].preset, period)}>进入模拟交易</button></div>
      {chartError ? <p role="alert">{chartError}</p> : chart?.symbol === selected.symbol && (chart.interval ?? "1d") === period ?
        <><p>{period === "1h" ? (chart.saved ? "更新失败，缓存截至 " : "已完成至 ") + chart.asof.slice(0,16).replace("T"," ") : chart.asof} · {chart.series.map(line => <b key={line.id} style={{color:line.color}}> {line.label} </b>)} · {chart.gap_label} · {period === "1h" ? "上一根 " + chart.previous_gap : chart.stale ? "历史信号，待更新" : chart.action_label}</p>
        {period === "1h" && <p className="hint">Yahoo Finance · {selected.market === "us" ? "纽约" : "香港"}时间 · 共 {chart.count} 根，展示最近 300 根。窗口按柱数计算，包含时段边界的半小时柱。仅比较线差，表格仍为日线信号。</p>}
        <KLineChart bars={chart.bars} overlays={chart.series} viewKey={chart.symbol+period}/></> : <p>读取行情与趋势线…</p>}
    </section>}
    <div className="watch-tools">
      <input placeholder="搜索代码或名称" aria-label="搜索观察股" value={query} onChange={e => search(e.target.value)}/>
      <select aria-label="市场" value={market} onChange={e => setMarket(e.target.value)}><option value="">全部市场</option>
        {Object.entries(markets).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select>
      {blue ? <select aria-label="主营行业" value={tag} onChange={e => setTag(e.target.value)}>
        <option value="">全部行业</option>{[...new Set(candidates.map(r => r.sector))].map(x => <option key={x}>{x}</option>)}
      </select> : <select aria-label="入选来源" value={tag} onChange={e => setTag(e.target.value)}><option value="">全部来源</option><option>确认段</option>{!trend && <option>短样本</option>}</select>}
      <select aria-label="信号" value={action} onChange={e => setAction(e.target.value)}><option value="">全部信号</option>
        <option value="buy">买入</option><option value="sell">卖出</option><option value="none">未触发</option><option value="stale">待更新</option><option value="pending">待计算</option><option value="error">更新失败</option></select>
      <select aria-label="信号变化" value={change} onChange={e => setChange(e.target.value)}>
        <option value="">全部变化</option>
        {["新增","持续","退出","反转","首条"].map(label => <option key={label}>{label}</option>)}
      </select>
      <span>{visible.length} / {candidates.length} 只</span>
    </div>
    <div className="obs-watchlist-table-wrap"><table className="obs-watchlist-table">
      <thead><tr>{["标的","市场","信号日","观察信号","变化","差值",...(blue ? ["主营行业","市值（亿）","币种"] : ["入选来源","确认超额","检验超额"]),"数据与依据"].map(x => <th key={x}>{x}</th>)}</tr></thead>
      <tbody>{visible.map(r => {
        const s = signals.get(r.symbol);
        const failure = snapshot?.errors[r.symbol];
        return <tr key={r.symbol} className={selected?.symbol === r.symbol ? "active" : ""}>
          <td><button className="linkish" onClick={() => { setPeriod("1d"); select(r); window.scrollTo(0,0); }}>{r.symbol} {r.name !== r.symbol && r.name}</button></td>
          <td>{markets[r.market]}</td><td>{s?.asof ?? "—"}{s?.stale && <small> · 待更新</small>}</td>
          <td className={failure || s?.stale ? "" : "sig-" + s?.action}>{failure ? "更新失败" : s?.stale ? "历史信号" : s?.action_label ?? "待计算"}</td>
          <td>{failure || s?.stale ? "—" : s?.change ?? "—"}</td><td>{failure ? "—" : s?.gap_label ?? "—"}</td><td>{r.tags.join(" · ")}</td>
          {blue ? <><td>{r.cap?.toLocaleString("zh-CN")}</td><td>{r.market === "us" ? "美元" : "港元"}</td></> : <><td>{pct(r.confirmExcess)}</td><td>{pct(r.holdoutExcess)}</td></>}
          <td className="sig-basis"><details><summary>{failure ? "查看失败原因" : !s ? "等待快照" : s.bars_source === "live" ? "行情源" : s.bars_source?.startsWith("本地") ? "存量日线" : s.bars_source}</summary>{failure || s?.basis}</details></td>
        </tr>;
      })}</tbody></table>{!visible.length && <p>没有符合条件的标的。</p>}</div>
  </main>;
}
