import { useEffect, useState } from "react";

const venues = { us: "美股", hk: "港股", cn: "A 股" };
type Book = {
  venue: keyof typeof venues; currency: string; initial: number; cash: number; equity: number;
  asof: string; stale: boolean; start: string;
  positions: { symbol: string; quantity: number; cost: number; last: number; asof: string }[];
  trades: { day: string; symbol: string; signal_day: string; gap: number; price: number; quantity: number; side: string; fee: number }[];
  pool: { symbol: string; source: string; excess: number; lot: number }[];
  curve: { day: string; equity: number; cash: number }[];
};
const money = (x: number) => x.toLocaleString("zh-CN", {minimumFractionDigits: 2, maximumFractionDigits: 2});
const pct = (x: number) => (x * 100).toFixed(2) + "%";
const tabs = ["当前持仓", "买卖记录", "股票池", "每日资产"];

export function TrendBooks() {
  const [books, setBooks] = useState<Book[]>([]);
  const [venue, select] = useState("us");
  const [tab, change] = useState(0);
  const [error, setError] = useState(false);
  useEffect(() => {
    const ctrl = new AbortController();
    let timer: number;
    async function load() {
      try {
        const res = await fetch("/api/v1/trend-books", {signal: ctrl.signal});
        if (!res.ok) throw Error();
        const data = await res.json();
        if (!ctrl.signal.aborted) { setBooks(data); setError(false); }
      } catch { if (!ctrl.signal.aborted) setError(true); }
      if (!ctrl.signal.aborted) timer = window.setTimeout(load, 60000);
    }
    void load();
    return () => { ctrl.abort(); window.clearTimeout(timer); };
  }, []);
  const b = books.find(x => x.venue === venue) ?? books[0];
  return <section className="trend-books">
    <strong>趋势线模拟 · 多项式 60 + 因果 SG 41</strong>
    {error && <p role="alert">更新失败，稍后自动重试</p>}
    {!b ? <p>等待回放结果</p> : <>
      <div className="trend-markets">{books.map(x => <button key={x.venue} aria-pressed={x.venue === b.venue}
        onClick={() => select(x.venue)}>
        <span>{venues[x.venue]} · {x.currency} · {x.asof}{x.stale && " 待更新"}</span>
        <strong>{money(x.equity)}　{pct(x.equity/x.initial-1)}</strong>
        <span>持仓 {x.positions.length} / {x.pool.length}　成交 {x.trades.length} 笔</span>
      </button>)}</div>
      <details><summary>查看{venues[b.venue]}明细 · 初始 {money(b.initial)} · 现金 {money(b.cash)} · 盈亏 {money(b.equity-b.initial)} {b.currency}</summary>
        <p className="hint">{b.start} 起独立模拟，每只预算为初始资金的 5%。收盘差值 ≥ 1.5% 买入，≤ −5% 卖出，下一有效日开盘执行。复权价模拟，单边成本 0.2%，不含真实排队和公司行动结算。收盘后独立更新，未并入手动账户。</p>
        <div className="desk-tabs">{tabs.map((t,i) => <button key={t} className={tab === i ? "active" : ""} onClick={() => change(i)}>{t}</button>)}</div>
        {tab === 2 && <p>2025-07-01 至 2026-06-30，按扣费后策略收益减去同期持有该股收益排序。只取正超额，名单固定。</p>}
        <div className="ledger-table"><table>
          <thead><tr>{[
            ["标的","数量","含费均价","收盘","市值","浮动盈亏","估值日"],
            ["成交日","标的","方向","数量","价格","费用","信号日","差值"],
            ["标的","确认超额","模拟交易单位","来源"],
            ["日期","资产","现金","持仓市值","累计收益"],
          ][tab].map(h => <th key={h}>{h}</th>)}</tr></thead>
          <tbody>
          {tab === 0 && b.positions.map(p => <tr key={p.symbol}><td>{p.symbol}</td><td>{p.quantity}</td><td>{money(p.cost)}</td><td>{money(p.last)}</td><td>{money(p.last*p.quantity)}</td><td>{money((p.last-p.cost)*p.quantity)}</td><td>{p.asof}</td></tr>)}
          {tab === 1 && [...b.trades].reverse().map(t => <tr key={t.day+t.symbol}><td>{t.day}</td><td>{t.symbol}</td><td>{t.side === "buy" ? "买入" : "卖出"}</td><td>{t.quantity}</td><td>{money(t.price)}</td><td>{money(t.fee)}</td><td>{t.signal_day}</td><td>{pct(t.gap)}</td></tr>)}
          {tab === 2 && b.pool.map(p => <tr key={p.symbol}><td>{p.symbol}</td><td>{pct(p.excess)}</td><td>{p.lot}</td><td>{p.source}</td></tr>)}
          {tab === 3 && [...b.curve].reverse().map(d => <tr key={d.day}><td>{d.day}</td><td>{money(d.equity)}</td><td>{money(d.cash)}</td><td>{money(d.equity-d.cash)}</td><td>{pct(d.equity/b.initial-1)}</td></tr>)}
          </tbody>
        </table></div>
      </details>
    </>}
  </section>;
}
