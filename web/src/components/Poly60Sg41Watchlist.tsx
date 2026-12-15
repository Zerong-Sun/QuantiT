import { useEffect, useState } from "react";
import { POLY60_SG41_WATCHLIST as pool, type WatchlistRow } from "../data/poly60Sg41Watchlist";
import { KLineChart, type OverlaySeries } from "./KLineChart";
import type { Bar } from "../types";

type Row = WatchlistRow & { tags: string[] };
type Signal = {
  market: string; symbol: string; asof: string; action: string; action_label: string;
  basis: string; gap_label: string; change?: string; stale?: boolean; bars_source: string; error?: string;
};
type Snapshot = { items: Signal[]; running: boolean; batch_size: number; done: number; errors: Record<string, string> };
type Chart = Signal & { bars: Bar[]; series: OverlaySeries[] };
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
  disabled?: boolean; onOpen: (market: string, symbol: string) => void;
}) {
  const [snapshot, setSnapshot] = useState<Snapshot>();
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
        const data = await read<Snapshot>("snapshot", { signal: ctrl.signal });
        if (ctrl.signal.aborted) return;
        setSnapshot(data); setError("");
        if (data.running) delay = 4000;
      } catch (e) { if (!ctrl.signal.aborted) setError(String(e)); }
      if (!ctrl.signal.aborted) timer = window.setTimeout(poll, delay);
    }
    void poll();
    return () => { ctrl.abort(); clearTimeout(timer); };
  }, [revision]);

  async function refresh(failed = false) {
    try {
      await read("refresh?failed_only=" + failed, { method: "POST" });
      update(n => n + 1);
    } catch (e) { setError(String(e)); }
  }
  const selectedSignal = snapshot?.items.find(s => s.symbol === selected?.symbol);
  useEffect(() => {
    setChart(undefined); setChartError("");
    if (!selected) return;
    const ctrl = new AbortController();
    read<Chart>("chart?" + new URLSearchParams({ market: selected.book, symbol: selected.symbol }), { signal: ctrl.signal })
      .then(v => { if (!ctrl.signal.aborted) v.error ? setChartError(v.error) : setChart(v); })
      .catch(e => { if (!ctrl.signal.aborted) setChartError(String(e)); });
    return () => ctrl.abort();
  }, [selected, selectedSignal?.asof, selectedSignal?.gap_label]);

  const signals = new Map(snapshot?.items.map(s => [s.symbol, s]));
  const visible = [...rows.values()].filter(r => {
    const signal = signals.get(r.symbol);
    const status = snapshot?.errors[r.symbol] ? "error" : signal?.stale ? "stale" : signal?.action ?? "pending";
    return (!market || market === r.market) && (!tag || r.tags.includes(tag))
      && (!change || (status !== "error" && status !== "stale" && signal?.change === change))
      && (!action || action === status) && (r.name + r.symbol).toLowerCase().includes(query.trim().toLowerCase());
  });
  return <main className="overview-page watch-page">
    <div className="page-heading"><div><p className="eyebrow">MARKET WATCH</p><h1>趋势线观察股单</h1>
      <p>{pool.comboLabel} · 差值 ≥ +1.50% 触发买入，≤ −5.00% 触发卖出。仅观察，无自动委托。</p></div>
      <button disabled={snapshot?.running} onClick={() => refresh()}>{snapshot?.running ? "更新中 " + snapshot.done + "/" + snapshot.batch_size : "刷新信号"}</button>
    </div>
    <p className="hint">固定候选池 · 确认段 {pool.cn.length} 只，短样本 {pool.shortObs.length} 只，合并后 {rows.size} 只。信号按各自最近完整日线计算，变化与前一交易日对比。</p>
    {error && <p role="alert">{error} <button onClick={() => update(n => n + 1)}>重试读取</button></p>}
    {snapshot && Object.keys(snapshot.errors).length > 0 && <button disabled={snapshot.running} onClick={() => refresh(true)}>重试失败项（{Object.keys(snapshot.errors).length}）</button>}
    {selected && <section className="watch-detail" key={selected.symbol}>
      <div className="watch-tools"><strong>{selected.symbol} · {selected.name}</strong>
        <button onClick={() => select(undefined)}>关闭图表</button>
        <button disabled={disabled} onClick={() => onOpen(selected.book, selected.symbol)}>进入模拟交易</button></div>
      {chartError ? <p role="alert">{chartError}</p> : chart?.symbol === selected.symbol ?
        <><p>{chart.asof} · <b style={{color:"#2563eb"}}>多项式 60</b> / <b style={{color:"#c26b18"}}>因果 SG 41</b> · {chart.gap_label} · {chart.stale ? "历史信号，待更新" : chart.action_label}</p>
        <KLineChart bars={chart.bars} overlays={chart.series} viewKey={chart.symbol}/></> : <p>读取日线与趋势线…</p>}
    </section>}
    <div className="watch-tools">
      <input placeholder="搜索代码或名称" aria-label="搜索观察股" value={query} onChange={e => search(e.target.value)}/>
      <select aria-label="市场" value={market} onChange={e => setMarket(e.target.value)}><option value="">全部市场</option>
        {Object.entries(markets).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select>
      <select aria-label="入选来源" value={tag} onChange={e => setTag(e.target.value)}><option value="">全部来源</option><option>确认段</option><option>短样本</option></select>
      <select aria-label="信号" value={action} onChange={e => setAction(e.target.value)}><option value="">全部信号</option>
        <option value="buy">买入</option><option value="sell">卖出</option><option value="none">未触发</option><option value="stale">待更新</option><option value="pending">待计算</option><option value="error">更新失败</option></select>
      <select aria-label="信号变化" value={change} onChange={e => setChange(e.target.value)}>
        <option value="">全部变化</option>
        {["新增","持续","退出","反转","首条"].map(label => <option key={label}>{label}</option>)}
      </select>
      <span>{visible.length} / {rows.size} 只</span>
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
