import { useEffect, useState } from "react";
import { assertJsonResponse } from "../jsonResponse";
import { Plot } from "./FactorLab";
import "./strategyPaper.css";

const markets = { equity: "美股", futures: "美国期货" };
type Market = keyof typeof markets;
type Book = {
  id: string;
  kind: Market;
  title: string;
  generation: 1 | 2;
  description: string;
  status: string;
  created: string;
  asof: string | null;
  next: string | null;
  capital: number;
  cash: number;
  equity: number;
  nav: { date: string; equity: number }[];
  trades: { date: string; symbol: string; side: "buy" | "sell"; quantity: number; price: number; fees: number }[];
  positions: { symbol: string; quantity: number; price: number }[];
  pending: { symbol: string; weight?: number; quantity?: number }[];
  refit?: {
    start: string; end: string; annual: number; base: number; drawdown: number;
    stress: number; trimmed: number; years: {year: number; net: number; base: number}[];
  };
  history: {
    series: { date: string; nav: number; base: number; stress: number }[];
    annual: number;
    drawdown: number;
    base: number;
    stress: number;
    benchmark: string;
    validation?: number;
    note: string;
  };
};
type Snapshot = { books: Book[]; warnings: string[]; updated: string };

const money = (n: number) => n.toLocaleString("zh-CN", { style: "currency", currency: "USD" });
const qty = (n: number) => n.toLocaleString("zh-CN", { maximumFractionDigits: 6 });
const pct = (n: number) => (n * 100).toFixed(2) + "%";
const version = (book: Book) => (book.generation === 2 ? "二代" : "一代");

function stamp(date: string) {
  if (!date || !date.includes("T")) return date;
  const d = new Date(date);
  return Number.isFinite(d.getTime()) ? d.toLocaleString("zh-CN", { hour12: false }) : date;
}

function bookId() {
  return new URLSearchParams(location.search).get("book") ?? "";
}

export function useStrategySnapshot() {
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [attempt, retry] = useState(0);
  useEffect(() => {
    let disposed = false;
    let active: AbortController | undefined;
    async function reload() {
      if (active) return;
      const controller = new AbortController();
      active = controller;
      const timeout = window.setTimeout(() => controller.abort(), 20000);
      setLoading(true);
      try {
        const response = await fetch("/api/v1/strategy-paper", { signal: controller.signal, cache: "no-store" });
        const text = await response.text();
        assertJsonResponse(response.headers.get("content-type"), text);
        const data = JSON.parse(text);
        if (!response.ok) throw new Error(data.detail || "无法读取模拟账本");
        if (!Array.isArray(data.books) || !Array.isArray(data.warnings) || !data.books.every((b: Book) =>
          b?.id && b.kind in markets && [b.nav, b.trades, b.positions, b.pending, b.history?.series].every(Array.isArray)
          && b.nav.every(p => Number.isFinite(p.equity))
          && b.history.series.every(p => [p.nav, p.base, p.stress].every(Number.isFinite))
        )) throw new Error("模拟账本格式异常");
        if (!disposed) {
          setSnapshot(data);
          setError("");
        }
      } catch (e) {
        if (!disposed) setError(controller.signal.aborted ? "模拟账本读取超时" : String(e));
      } finally {
        window.clearTimeout(timeout);
        active = undefined;
        if (!disposed) setLoading(false);
      }
    }
    const refresh = () => { if (!document.hidden) void reload(); };
    void reload();
    const timer = window.setInterval(refresh, 60_000);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      disposed = true;
      active?.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [attempt]);
  return { snapshot, error, loading, refresh: () => retry(n => n + 1) };
}

function Picker({ books, book, choose }: { books: Book[]; book: Book; choose: (id: string) => void }) {
  const groups = (Object.keys(markets) as Market[]).map(kind => ({
    kind,
    items: books.filter(b => b.kind === kind).sort((a, b) => b.generation - a.generation),
  })).filter(g => g.items.length > 0);
  return <aside className="sp-picker">
    <label className="sp-select">切换策略
      <select value={book.id} onChange={e => choose(e.target.value)}>
        {groups.map(({kind, items}) => <optgroup key={kind} label={markets[kind]}>
          {items.map(b => <option key={b.id} value={b.id}>{markets[kind]} · {version(b)} · {b.title}{!b.created && "（仅复核）"}</option>)}
        </optgroup>)}
      </select>
    </label>
    <div className="sp-list">
      {groups.map(({ kind, items }) => <section key={kind} aria-label={markets[kind]}>
        <header><h2>{markets[kind]}</h2><span>历史净年化</span></header>
        {items.map(item => <button key={item.id} data-book={item.id} aria-pressed={item.id === book.id} onClick={() => choose(item.id)}>
          <span>{item.title}<small>{version(item)} · {item.created ? "前瞻模拟" : "仅历史复核"}</small></span>
          <strong className={item.history.annual < 0 ? "sp-negative" : ""}>{pct(item.history.annual)}</strong>
        </button>)}
      </section>)}
    </div>
  </aside>;
}

function Ledger({ book }: { book: Book }) {
  const { positions, trades, pending } = book;
  const [query, setQuery] = useState("");
  const unit = book.kind === "futures" ? "张" : "股";
  const filter = ({symbol}: {symbol: string}) => symbol.toUpperCase().includes(query.trim().toUpperCase());
  const entries = [
    { id: "pending", name: "待执行目标", columns: ["代码", "目标权重", "目标数量（"+unit+"）"], data: pending,
      rows: pending.filter(filter).map(p => [p.symbol, p.weight == null ? "—" : pct(p.weight),
        p.quantity == null ? "—" : qty(p.quantity)]) },
    { id: "positions", name: "当前持仓", columns: ["代码", "持仓数量（"+unit+"）", "标记价"], data: positions,
      rows: positions.filter(filter).map(p => [p.symbol, qty(p.quantity), qty(p.price)]) },
    { id: "trades", name: "模拟成交", columns: ["日期", "代码", "方向", "数量（"+unit+"）", "成交价", "费用"], data: trades,
      rows: trades.filter(filter).reverse().map(t => [t.date, t.symbol, t.side === "buy" ? "买入" : "卖出",
        qty(t.quantity), qty(t.price), money(t.fees)]) },
  ];
  return <div className="sp-ledger">
    <div className="sp-row">
      <h3>交易明细</h3>
      <label>筛选代码<input type="search" value={query} onChange={e => setQuery(e.target.value)} /></label>
    </div>
    {entries.map(e => <details key={e.name} id={"sp-"+e.id}>
      <summary>{e.name} · {e.data.length}</summary>
      {e.rows.length > 0 ? <div className="sp-scroll"><table>
        <thead><tr>{e.columns.map(c => <th key={c}>{c}</th>)}</tr></thead>
        <tbody>{e.rows.map((row, i) => <tr key={i}>{row.map((v, j) => <td key={j}>{v}</td>)}</tr>)}</tbody>
      </table></div> : <p>{e.data.length ? "没有符合筛选条件的代码。" : "暂无"+e.name+"。"}</p>}
    </details>)}
    <small>目标为计划仓位，只有模拟成交才计入持仓。{book.kind === "futures" && "负数表示空头。"}</small>
  </div>;
}

function Forward({ book }: { book: Book }) {
  const gain = book.equity - book.capital;
  const nav = book.nav;
  const ledger = { pending: "待执行", positions: "持仓", trades: "成交" };
  function showEntries(id: string) {
    const target = document.getElementById("sp-"+id);
    if (!(target instanceof HTMLDetailsElement)) return;
    target.open = true;
    target.querySelector("summary")?.focus();
    target.scrollIntoView({block:"center"});
  }
  return <section className="sp-forward" aria-label="前瞻模拟">
    <div className="sp-row"><h3>前瞻模拟 · 美元</h3>
      <small>开户 {stamp(book.created)}　{book.asof ? "估值 "+book.asof : "尚未估值"}</small>
    </div>
    <dl className="fl-stats">
      <div><dt>账户权益</dt><dd>{money(book.equity)}</dd></div>
      <div><dt>累计盈亏</dt><dd>{money(gain)}</dd></div>
      <div><dt>累计收益</dt><dd>{book.capital > 0 ? pct(gain/book.capital) : "—"}</dd></div>
      <div><dt>现金</dt><dd>{money(book.cash)}</dd></div>
    </dl>
    {nav.length >= 2 ?
      <div className={nav.length < 7 ? "sp-short" : undefined}>
        <Plot data={nav.map(p => ({ date: p.date, v: p.equity }))} title="模拟权益" format={money} />
      </div> :
      <div className="sp-start">
        <span>起始资金 {money(book.capital)}</span>
        <span>{nav.length ? "仅一个记录点，下次记账后显示权益曲线。" : "等待首次记账。"}</span>
      </div>}
    <div className="sp-row sp-next">
      <span>{book.next ? "下一预定执行日（美东） "+book.next : "暂无预定执行日"}</span>
      <div>{(Object.keys(ledger) as (keyof typeof ledger)[]).map(id =>
        <button key={id} aria-controls={"sp-"+id} onClick={() => showEntries(id)}>{ledger[id]} {book[id].length}</button>)}</div>
    </div>
    <small className="sp-assumptions">{book.kind === "equity"
      ? "按开盘价折算碎股，单边费用 0.10%，除息日计入现金。固定股票池缺数时暂停选股。"
      : "按结算价模拟成交，每张每边 53 美元。未模拟保证金和盘中强平。"}
      {" "}收盘后更新，错过信号不补单。</small>
  </section>;
}

function Refit({book}: {book: Book}) {
  const r = book.refit;
  if (!r) return null;
  const ahead = r.years.filter(y => y.net > y.base).length;
  return <details className="fl-detail sp-refit">
    <summary>逐年重训检验 · {r.years.length} 年中有 {ahead} 年跑赢基准</summary>
    <p>{r.start} 至 {r.end}。每年只用首个信号前已结算的样本重训，持仓和资金跨年延续。
      这是补充检验，与上面的历史复核共享部分样本，不改变前瞻模型。</p>
    <dl className="fl-stats">
      <div><dt>重训净年化</dt><dd>{pct(r.annual)}</dd></div>
      <div><dt>基准年化</dt><dd>{pct(r.base)}</dd></div>
      <div><dt>最大回撤</dt><dd>{pct(r.drawdown)}</dd></div>
      <div><dt>双倍成本年化</dt><dd>{pct(r.stress)}</dd></div>
    </dl>
    <div className="sp-scroll"><table>
      <thead><tr><th>入场年</th><th>策略收益</th><th>{book.history.benchmark}</th><th>收益差</th></tr></thead>
      <tbody>{r.years.map(y => <tr key={y.year}><td>{y.year}</td><td>{pct(y.net)}</td>
        <td>{pct(y.base)}</td><td>{pct(y.net-y.base)}</td></tr>)}</tbody>
    </table></div>
    <p className="fl-caption">末年只统计已结算区间。去掉相对表现最好的三个{book.kind === "equity" ? "月" : "结算区间"}，
      策略年化比基准{r.trimmed >= 0 ? "高" : "低"} {(Math.abs(r.trimmed)*100).toFixed(2)} 个百分点。</p>
  </details>;
}

function History({ history }: { history: Book["history"] }) {
  const [view, setView] = useState("净值");
  const rows = history.series;
  const drawdown = view === "回撤";
  const stress = view === "双倍成本";
  let peak = 1, baseline = 1;
  const data = rows.map(({date, nav, base, stress: charged}) => {
    peak = Math.max(peak, nav);
    baseline = Math.max(baseline, base);
    return { date, v: drawdown ? nav / peak - 1 : stress ? charged : nav, b: drawdown ? base / baseline - 1 : base };
  });
  return <section className="fl-detail sp-history" aria-label="历史复核">
    <div className="sp-row">
      <div><h2>历史复核</h2>{rows.length > 0 && <small>{rows[0].date} 至 {rows[rows.length-1].date}</small>}</div>
      <div className="fl-segment">{["净值","回撤","双倍成本"].map(label =>
        <button key={label} aria-pressed={view === label} onClick={() => setView(label)}>{label}</button>)}</div>
    </div>
    <dl className="fl-stats">
      <div><dt>扣费年化</dt><dd>{pct(history.annual)}</dd></div>
      <div><dt>基准年化</dt><dd>{pct(history.base)}</dd></div>
      <div><dt>最大回撤</dt><dd>{pct(history.drawdown)}</dd></div>
      <div><dt>双倍成本年化</dt><dd>{pct(history.stress)}</dd></div>
    </dl>
    <Plot key={view} data={data} title={stress ? "双倍成本净值" : "策略"+view}
      reference={history.benchmark} format={drawdown ? pct : v => v.toFixed(3)} />
    <p className="fl-caption">历史复核不计入前瞻盈亏。{stress ? "仅策略交易成本加倍，基准不变。" :
      drawdown ? "各条曲线分别按自身历史最高净值计算回撤。" : "策略与基准均从 1 开始。"}
      {history.validation != null && "验证期净年化 "+pct(history.validation)+"。"}{history.note}</p>
  </section>;
}

function Detail({ book }: { book: Book }) {
  return <div className="sp-main">
    <article className="fl-detail">
      <div className="sp-row">
        <span className="sp-label">{markets[book.kind]}　/　{version(book)}</span>
        <span className={book.created ? "fl-tag" : "sp-research"}>{book.status}</span>
      </div>
      <h2>{book.title}</h2>
      <p>{book.description}</p>
      {book.created ? <Forward book={book}/> :
        <p className="sp-start">仅历史复核，未开立前瞻模拟账户。</p>}
    </article>
    <History history={book.history}/>
    <Refit book={book}/>
    {book.created && <section className="fl-detail"><Ledger book={book}/></section>}
    <a href={book.kind === "equity" ? "/equity-lab" : "/futures"}>查看{markets[book.kind]}一代策略的因子与验证依据 →</a>
  </div>;
}

export function StrategyPaper() {
  const [selected, select] = useState(bookId);
  const {snapshot, error, loading, refresh} = useStrategySnapshot();
  const books = snapshot?.books ?? [];
  const match = books.find(b => b.id === selected);
  const book = match ?? books.find(b => b.created && b.generation === 2) ?? books.find(b => b.created) ?? books[0];
  function choose(id: string) {
    const url = new URL(location.href);
    url.searchParams.set("book", id);
    window.history.replaceState(window.history.state, "", url);
    select(id);
  }
  return <main className="overview-page factor-lab sp">
    <header className="page-heading">
      <div><h1>策略模拟</h1><p>{snapshot && books.length > 0 &&
        books.filter(b => b.created).length+" 个前瞻账户 · "+books.length+" 项历史复核 · "}仅模拟，未连接券商。</p></div>
      <div className="sp-row">
        <a href={book ? "/round3?market="+book.kind : "/round3"}>第三轮验收 →</a>
        {snapshot?.updated && <small>更新于 {stamp(snapshot.updated)}</small>}
        <button disabled={loading} onClick={refresh}>{loading ? "读取中…" : error ? "重试" : "刷新账本"}</button>
      </div>
    </header>
    {error && <p className="sp-warning" role="alert">{error}{snapshot && "。当前保留上次读取的结果。"}</p>}
    {snapshot?.warnings.map((w,i) => <p className="sp-warning" role="status" key={i}>{w}</p>)}
    {snapshot && Date.now() - Date.parse(snapshot.updated) > 7200000 &&
      <p className="sp-warning" role="status">本机账本超过两小时没有刷新，请核对更新时间和估值日期。</p>}
    {selected && book && !match && <p className="sp-warning">所选策略暂不可用，当前展示「{book.title}」。</p>}
    {book ? <div className="sp-layout">
      <Picker books={books} book={book} choose={choose}/>
      <Detail key={book.id} book={book}/>
    </div> : snapshot && <p>本机尚未发布策略账本。</p>}
  </main>;
}
