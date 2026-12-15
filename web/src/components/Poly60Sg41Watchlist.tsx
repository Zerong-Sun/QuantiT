import { useEffect, useState } from "react";
import { POLY60_SG41_WATCHLIST as pool, type WatchlistRow } from "../data/poly60Sg41Watchlist";
import { KLineChart, type OverlaySeries } from "./KLineChart";
import type { Bar } from "../types";

type Row = WatchlistRow & { tags: string[] };
type Signal = {
  market: string; symbol: string; asof: string; action: string; action_label: string;
  basis: string; gap_label: string; change?: string; stale?: boolean; bars_source: string; error?: string;
};
type Snapshot = { pool?: {market:string; symbol:string; excess:number}[]; skipped?: number; items: Signal[]; running: boolean; batch_size: number; done: number; errors: Record<string, string> };
type Chart = Signal & { bars: Bar[]; series: OverlaySeries[] };
const methods = {
  poly: { label: "多项式 60/阶2 + 因果 SG 41/阶2", preset: "polyreg_60_2_savgol_41_2" },
  ema: { label: "EMA 8 / 30", preset: "ema_8_30" },
  sma: { label: "SMA 50 / 200", preset: "sma_50_200" },
};
type Method = keyof typeof methods;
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
  if (!response.ok) throw new Error("观察服务返回 " + response.status);
  return response.json();
}

export function Poly60Sg41Watchlist({ disabled, onOpen }: {
  disabled?: boolean; onOpen: (market: string, symbol: string, preset: string) => void;
}) {
  const [trend, setTrend] = useState(false);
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
  const [chart, setChart] = useState<Chart>();
  const [chartError, setChartError] = useState("");
  useEffect(() => {
    const ctrl = new AbortController();
    let timer: number;
    async function poll() {
      let delay = 30000;
      try {
        const pairs = await Promise.all(chosen.map(async m =>
          [m, await read<Snapshot>("snapshot" + (trend ? "?trend=true&method=" + m : m === "poly" ? "" : "?method=" + m), { signal: ctrl.signal })] as const));
        if (ctrl.signal.aborted) return;
        setResults(Object.fromEntries(pairs)); setError("");
        if (pairs.some(([, data]) => data.running)) delay = 4000;
      } catch (e) { if (!ctrl.signal.aborted) setError(String(e)); }
      if (!ctrl.signal.aborted) timer = window.setTimeout(poll, delay);
    }
    void poll();
    return () => { ctrl.abort(); clearTimeout(timer); };
  }, [revision, chosen, trend]);

  async function refresh(failed = false) {
    try {
      await Promise.all((failed ? [method] : chosen).map(m =>
        read("refresh?method=" + m + "&trend=" + trend + "&failed_only=" + failed, { method: "POST" })));
      setNotice(failed ? "已重试当前方法失败项" : "已检查所选方法");
      update(n => n + 1);
    } catch (e) { setError(String(e)); }
  }
  const selectedSignal = snapshot?.items.find(s => s.symbol === selected?.symbol);
  useEffect(() => {
    setChart(undefined); setChartError("");
    if (!selected) return;
    const ctrl = new AbortController();
    read<Chart>("chart?" + new URLSearchParams({ market: selected.book, symbol: selected.symbol, method }), { signal: ctrl.signal })
      .then(v => { if (!ctrl.signal.aborted) v.error ? setChartError(v.error) : setChart(v); })
      .catch(e => { if (!ctrl.signal.aborted) setChartError(String(e)); });
    return () => ctrl.abort();
  }, [selected, method, selectedSignal?.asof, selectedSignal?.gap_label]);

  const maps = new Map(chosen.map(m => [m, new Map(results[m]?.items.map(s => [s.symbol, s]))]));
  const signals = maps.get(method)!;
  const candidates: Row[] = trend ? (snapshot?.pool ?? []).map(p => ({
    market:p.market, symbol:p.symbol, name:rows.get(p.symbol)?.name ?? p.symbol, book:p.market,
    tags:["确认段"], source:"trend", selectionBasis:"2025-07 至 2026-06",
    confirmExcess:p.excess, confirmRet:null, holdoutRet:null, holdoutExcess:null,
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
      <select aria-label="观察范围" value={trend ? "trend" : "original"} onChange={e => {
        setTrend(e.target.value === "trend"); setResults({}); setTag(""); select(undefined); setNotice("");
      }}><option value="original">原观察池 · 123 只</option><option value="trend">三地趋势模拟 · 60 只</option></select>
      <strong>刷新方法</strong>
      {(Object.keys(methods) as Method[]).map(m => <label key={m}>
        <input type="checkbox" checked={chosen.includes(m)} disabled={chosen.length === 1 && chosen[0] === m}
          onChange={e => {
            const next = e.target.checked ? [...chosen, m] : chosen.filter(x => x !== m);
            choose(next); setMethod(e.target.checked ? m : next.includes(method) ? method : next[0]);
            select(undefined); setNotice("");
          }}/> {methods[m].label}</label>)}
      <select aria-label="查看方法" value={method} onChange={e => { setMethod(e.target.value as Method); select(undefined); }}>
        {chosen.map(m => <option key={m} value={m}>{methods[m].label}</option>)}
      </select>
      {chosen.length > 1 && <label><input type="checkbox" checked={agree} onChange={e => setAgree(e.target.checked)}/> 仅同日买卖一致</label>}
    </div>
    {notice && !running && <p role="status">{notice} · {chosen.map(m => methods[m].label + " 复用 " + (results[m]?.skipped ?? 0) + " 只").join(" · ")}</p>}
    {trend ? <p className="hint">每个市场 20 只 · 确认超额为原多项式方法在 2025 年 7 月至 2026 年 6 月相对持有该股的收益差。切换方法只影响观察结果。</p> : <p className="hint">固定候选池 · 确认段 {pool.cn.length} 只，短样本 {pool.shortObs.length} 只，合并后 {rows.size} 只。信号按各自最近完整日线计算，变化与前一交易日对比。确认与检验超额仅属于原多项式组合。</p>}
    {error && <p role="alert">{error} <button onClick={() => update(n => n + 1)}>重试读取</button></p>}
    {snapshot && Object.keys(snapshot.errors).length > 0 && <button disabled={snapshot.running} onClick={() => refresh(true)}>重试失败项（{Object.keys(snapshot.errors).length}）</button>}
    {selected && <section className="watch-detail" key={selected.symbol}>
      <div className="watch-tools"><strong>{selected.symbol} · {selected.name}</strong>
        <button onClick={() => select(undefined)}>关闭图表</button>
        <button disabled={disabled} onClick={() => onOpen(selected.book, selected.symbol, methods[method].preset)}>进入模拟交易</button></div>
      {chartError ? <p role="alert">{chartError}</p> : chart?.symbol === selected.symbol ?
        <><p>{chart.asof} · {chart.series.map(line => <b key={line.id} style={{color:line.color}}> {line.label} </b>)} · {chart.gap_label} · {chart.stale ? "历史信号，待更新" : chart.action_label}</p>
        <KLineChart bars={chart.bars} overlays={chart.series} viewKey={chart.symbol}/></> : <p>读取日线与趋势线…</p>}
    </section>}
    <div className="watch-tools">
      <input placeholder="搜索代码或名称" aria-label="搜索观察股" value={query} onChange={e => search(e.target.value)}/>
      <select aria-label="市场" value={market} onChange={e => setMarket(e.target.value)}><option value="">全部市场</option>
        {Object.entries(markets).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select>
      <select aria-label="入选来源" value={tag} onChange={e => setTag(e.target.value)}><option value="">全部来源</option><option>确认段</option>{!trend && <option>短样本</option>}</select>
      <select aria-label="信号" value={action} onChange={e => setAction(e.target.value)}><option value="">全部信号</option>
        <option value="buy">买入</option><option value="sell">卖出</option><option value="none">未触发</option><option value="stale">待更新</option><option value="pending">待计算</option><option value="error">更新失败</option></select>
      <select aria-label="信号变化" value={change} onChange={e => setChange(e.target.value)}>
        <option value="">全部变化</option>
        {["新增","持续","退出","反转","首条"].map(label => <option key={label}>{label}</option>)}
      </select>
      <span>{visible.length} / {candidates.length} 只</span>
    </div>
    <div className="obs-watchlist-table-wrap"><table className="obs-watchlist-table">
      <thead><tr>{["标的","市场","信号日","观察信号","变化","差值","入选来源","确认超额","检验超额","数据与依据"].map(x => <th key={x}>{x}</th>)}</tr></thead>
      <tbody>{visible.map(r => {
        const s = signals.get(r.symbol);
        const failure = snapshot?.errors[r.symbol];
        return <tr key={r.symbol} className={selected?.symbol === r.symbol ? "active" : ""}>
          <td><button className="linkish" onClick={() => { select(r); window.scrollTo(0,0); }}>{r.symbol} {r.name !== r.symbol && r.name}</button></td>
          <td>{markets[r.market]}</td><td>{s?.asof ?? "—"}{s?.stale && <small> · 待更新</small>}</td>
          <td className={failure || s?.stale ? "" : "sig-" + s?.action}>{failure ? "更新失败" : s?.stale ? "历史信号" : s?.action_label ?? "待计算"}</td>
          <td>{failure || s?.stale ? "—" : s?.change ?? "—"}</td><td>{failure ? "—" : s?.gap_label ?? "—"}</td><td>{r.tags.join(" · ")}</td>
          <td>{pct(r.confirmExcess)}</td><td>{pct(r.holdoutExcess)}</td>
          <td className="sig-basis"><details><summary>{failure ? "查看失败原因" : !s ? "等待快照" : s.bars_source === "live" ? "行情源" : s.bars_source?.startsWith("本地") ? "存量日线" : s.bars_source}</summary>{failure || s?.basis}</details></td>
        </tr>;
      })}</tbody></table>{!visible.length && <p>没有符合条件的标的。</p>}</div>
  </main>;
}
