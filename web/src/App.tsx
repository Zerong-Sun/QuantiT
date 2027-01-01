import { StrategyLab } from "./components/StrategyLab";
import { Round3 } from "./components/Round3";
import { SystemRisk } from "./components/SystemRisk";
import { EquityRisk } from "./components/EquityRisk";
import { StrategyPaper } from "./components/StrategyPaper";
import { UsAuto } from "./components/UsAuto";
import { HkAuto } from "./components/HkAuto";
import { FactorLab } from "./components/FactorLab";
import { RuntimeBoard } from "./components/RuntimeBoard";
import { Coverage, Compare } from "./components/MarketData";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { api } from "./api";
import { StrategyOverview, bookState } from "./components/StrategyOverview";
import { BookLedger } from "./components/BookLedger";
import { KLineChart } from "./components/KLineChart";
import { NewsPolicyBoard } from "./components/NewsPolicyBoard";
import { SpecialSituationsPage } from "./components/SpecialSituationsPage";
import { FundamentalsPage } from "./components/FundamentalsPage";
import { NotesBoard } from "./components/NotesBoard";
import "./components/newsPolicy.css";
import { CloseloopPage } from "./components/CloseloopPage";
import { HistoryPage } from "./components/HistoryPage";
import { ObservatoryPage } from "./components/ObservatoryPage";
import { IndicesPage } from "./components/IndicesPage";
import { TrendBooks } from "./components/TrendBooks";
import { TrendLinePanel } from "./components/TrendLinePanel";
import { Poly60Sg41Watchlist } from "./components/Poly60Sg41Watchlist";
import { InstrumentProfileCard } from "./components/InstrumentProfileCard";
import type { CrossEvent, OverlaySeries } from "./components/KLineChart";
import { PortfolioPage } from "./components/PortfolioPage";
import { ReasonBanner, signalRationale } from "./components/ReasonBanner";
import { canSubmitOrder } from "./orderEligibility";
import { ResizableCard } from "./components/ResizableCard";
import { StrategyDesk } from "./components/StrategyDesk";
import { TradeToasts, toastsFromTrades, type TradeToastItem } from "./components/TradeToasts";
import { DEFAULT_SYMBOL, DESK_MARKET_IDS, marketUi } from "./markets/config";
import { instrumentLabel, usesNameCodeLabel } from "./markets/display";
import type {
  Account,
  Bar,
  Instrument,
  Market,
  Note,
  Order,
  Position,
  Quote,
  SignalBundle,
  Strategy,
  Trade,
  Runner,
} from "./types";

const POLL_MS = 15_000;
type DeskTab = "blotter" | "strategies" | "notes" | "news";
const areas = [
  { title: "组合监控", pages: [["overview", "运行总览"], ["runtime", "自动与提醒"], ["portfolio", "资产组合"], ["history", "逐日历史"], ["coverage", "数据来源"]] },
  { title: "市场观察", pages: [["watchlist", "观察股单"], ["indices", "指数看板"], ["observatory", "宏观、新闻与因子表现"]] },
  { title: "模拟交易", pages: [["desk", "交易台"], ["strategy-paper", "策略模拟"], ["hk-auto", "港股正股与轮证"], ["us-auto", "美股多空"]] },
  { title: "策略研究", pages: [["factor-lab", "因子研究室"], ["equity-lab", "美股策略验证"], ["equity-risk", "美股仓位风控"], ["system-risk", "系统风险与宏观事件"], ["futures", "美国期货"], ["round3", "第三轮验收"], ["library", "策略与股票池"], ["research", "模型实验与闭环"], ["compare", "趋势与因子检验"], ["special-situations", "特殊情形"], ["fundamentals", "基本面估值"]] },
] as const;
type Page = typeof areas[number]["pages"][number][0];

function readPage(): Page {
  const path = (location.hash.startsWith("#/") ? location.hash.slice(1) : location.pathname).replace(/\/+$/, "");
  for (const area of areas) for (const [id] of area.pages) if (path === "/" + id) return id;
  return "overview";
}

function fmt(n: number | null | undefined, digits = 2): string {
  if (n === null || n === undefined || Number.isNaN(n)) {
    return "—";
  }
  return n.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function App() {
  const [markets, setMarkets] = useState<Market[]>([]);
  const [market, setMarket] = useState("us");
  const [symbol, setSymbol] = useState("JNJ");
  const [query, setQuery] = useState("JNJ");
  const [interval, setInterval] = useState("1d");
  const [instrument, setInstrument] = useState<Instrument | null>(null);
  const [quote, setQuote] = useState<Quote | null>(null);
  const [bars, setBars] = useState<Bar[]>([]);
  const [trendOverlays, setTrendOverlays] = useState<OverlaySeries[]>([]);
  const [trendCrosses, setTrendCrosses] = useState<CrossEvent[]>([]);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [positions, setPositions] = useState<Position[]>([]);
  const [orders, setOrders] = useState<Order[]>([]);
  const [trades, setTrades] = useState<Trade[]>([]);
  const [strategies, setStrategies] = useState<Strategy[]>([]);
  const [strategyId, setStrategyId] = useState("");
  const [signals, setSignals] = useState<SignalBundle | null>(null);
  const [notes, setNotes] = useState<Note[]>([]);
  const [runner, setRunner] = useState<Runner | null>(null);
  const [desk, setDesk] = useState<DeskTab>("blotter");
  const [qty, setQty] = useState(100);
  const [submitting, setSubmitting] = useState(false);
  const [runnerBusy, setRunnerBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [selectedOrder, setSelectedOrder] = useState<Order | null>(null);
  const [error, setError] = useState("");
  const [symbolError, setSymbolError] = useState("");
  const [symbolLoading, setSymbolLoading] = useState(true);
  const [blotterLoading, setBlotterLoading] = useState(true);
  const [deskLoading, setDeskLoading] = useState(true);
  const [page, setPage] = useState<Page>(readPage);
  const area = areas.find(group => group.pages.some(([id]) => id === page))!;
  useEffect(() => {
    const title = area.pages.find(([id]) => id === page)?.[1];
    document.title = title + " · QuantiT";
  }, [area, page]);
  const [libraryId, setLibraryId] = useState("");
  const blotterGen = useRef(0);
  const symbolLoadGen = useRef(0);
  const [watchPreset, setWatchPreset] = useState("");
  const pendingSearch = useRef<AbortController | null>(null);
  const pendingSymbol = useRef<AbortController | null>(null);
  const userLoadGen = useRef(0);
  const viewRef = useRef({ market: "us", symbol: "JNJ" });
  const seenTradeIds = useRef<Set<number> | null>(null);
  const [tradeToasts, setTradeToasts] = useState<TradeToastItem[]>([]);

  const ui = marketUi(market);
  const account = accounts.find((a) => a.market_id === market);
  const currentMarket = markets.find((m) => m.id === market);

  async function loadBlotter(opts?: { quiet?: boolean }) {
    if (!opts?.quiet) {
      setBlotterLoading(true);
    }
    try {
      const gen = ++blotterGen.current;
      const ledger = page === "desk";
      const jobs = [api.runner().then(v => { if (gen === blotterGen.current) setRunner(v); })];
      if (ledger || page === "overview") jobs.push(api.accounts().then(v => { if (gen === blotterGen.current) setAccounts(v); }));
      if (ledger) jobs.push(
        api.positions(market).then(v => { if (gen === blotterGen.current) setPositions(v); }),
        api.orders(market).then(v => { if (gen === blotterGen.current) setOrders(v); }),
        api.trades(market).then(tr => {
          if (gen !== blotterGen.current) return;
          setTrades(tr);
          const seen = seenTradeIds.current;
          if (seen === null) {
            seenTradeIds.current = new Set(tr.map((t) => t.id));
          } else {
            const fresh = tr.filter((t) => !seen.has(t.id));
            for (const t of fresh) {
              seen.add(t.id);
            }
            if (fresh.length) {
              setTradeToasts((prev) => [...toastsFromTrades(fresh), ...prev].slice(0, 4));
            }
          }
        }));
      const results = await Promise.allSettled(jobs);
      const failed = results.find(r => r.status === "rejected");
      if (failed?.status === "rejected" && gen === blotterGen.current) throw failed.reason;
    } finally { setBlotterLoading(false); }
  }

  async function loadSymbol(
    nextMarket: string,
    nextSymbol: string,
    nextInterval = interval,
    opts?: { quiet?: boolean },
  ) {
    viewRef.current = { market: nextMarket, symbol: nextSymbol };
    if (opts?.quiet && userLoadGen.current) {
      return;
    }
    if (opts?.quiet && pendingSymbol.current) return;
    pendingSymbol.current?.abort();
    if (!opts?.quiet) pendingSearch.current?.abort();
    const controller = new AbortController();
    pendingSymbol.current = controller;
    const {signal} = controller;
    const timeout = window.setTimeout(() => controller.abort(), 30000);
    const gen = ++symbolLoadGen.current;
    if (!opts?.quiet) {
      userLoadGen.current = gen;
    }
    if (!opts?.quiet) {
      setError("");
      setSymbolError("");
      setSymbol(nextSymbol);
      setQuery(nextSymbol);
      setInstrument(null);
      setQuote(null);
      setBars([]);
      setTrendOverlays([]);
      setTrendCrosses([]);
      setSignals(null);
      setSelectedOrder(null);
      setMessage("");
      setSymbolLoading(true);
    }
    try {
      const failures: string[] = [];
      async function part<T>(label: string, request: Promise<T>, apply: (value: T) => void) {
        try {
          const value = await request;
          if (gen === symbolLoadGen.current) apply(value);
        } catch (err) { failures.push(label + "：" + String(err)); }
      }
      await Promise.all([
        part("标的", api.instrument(nextMarket, nextSymbol, signal), inst => {
          setInstrument(inst); setSymbol(inst.symbol);
          if (!opts?.quiet) setQuery(inst.symbol);
        }),
        part("报价", api.quote(nextMarket, nextSymbol, signal), setQuote),
        part("K 线", api.bars(nextMarket, nextSymbol, nextInterval, signal).catch(async reason => {
          if (signal.aborted || nextInterval !== "1d" || opts?.quiet) throw reason;
          const res = await fetch("/api/v1/desk/daily?" + new URLSearchParams({ market: nextMarket, symbol: nextSymbol }), {signal});
          if (!res.ok) throw reason;
          const saved: {bars: Bar[]} = await res.json();
          if (!saved.bars.length) throw reason;
          failures.push("仅展示已保存日线，截至 " + saved.bars[saved.bars.length - 1].time);
          return saved.bars;
        }), setBars),
        part("策略信号", api.signals(nextMarket, nextSymbol, signal), setSignals),
      ]);
      if (gen === symbolLoadGen.current) setSymbolError(failures.join(" · "));
    } catch (err) {
      if (gen !== symbolLoadGen.current) {
        return;
      }
      setSymbolError(err instanceof Error ? err.message : String(err));
    } finally {
      window.clearTimeout(timeout);
      if (pendingSymbol.current === controller) pendingSymbol.current = null;
      if (!opts?.quiet && userLoadGen.current === gen) {
        userLoadGen.current = 0;
      }
      if (!opts?.quiet && gen === symbolLoadGen.current) {
        setSymbolLoading(false);
      }
    }
  }

  function goPage(next: Page) {
    if (next === page) return;
    const url = next === "overview" ? "/" : "/" + next;
    window.history.pushState({ page: next }, "", url);
    setPage(next);
    window.scrollTo(0, 0);
  }

  useEffect(() => {
    const onPop = () => setPage(readPage());
    window.addEventListener("popstate", onPop);
    window.addEventListener("hashchange", onPop);
    return () => {
      window.removeEventListener("popstate", onPop);
      window.removeEventListener("hashchange", onPop);
    };
  }, []);

  useEffect(() => {
    api.markets().then(setMarkets).catch(err => setError(String(err)));
  }, []);

  useEffect(() => {
    if (page !== "desk" && page !== "library") return;
    let active = true;
    setDeskLoading(true);
    api.strategies().then(cats => {
      if (!active) return;
      setStrategies(cats);
      setStrategyId(cats.find(s => s.book_id === market)?.id ?? "");
    }).catch(err => { if (active) setError(String(err)); })
      .finally(() => { if (active) setDeskLoading(false); });
    return () => { active = false; };
  }, [page, market]);

  useEffect(() => {
    if (page === "desk" && desk === "notes") api.notes().then(setNotes).catch(err => setError(String(err)));
  }, [page, desk]);

  useEffect(() => {
    if (page === "desk" && !userLoadGen.current) void loadSymbol(market, symbol);
    return () => {
      pendingSearch.current?.abort();
      pendingSymbol.current?.abort();
      symbolLoadGen.current++;
      userLoadGen.current = 0;
    };
  }, [page]);

  useEffect(() => {
    seenTradeIds.current = null;
    setTrades([]); setOrders([]); setPositions([]);
    let active = true;
    let timer: number;
    async function poll() {
      if (!document.hidden) {
        try { await loadBlotter({ quiet: true }); } catch (err) { if (active) setError(String(err)); }
      }
      if (active) timer = window.setTimeout(poll, POLL_MS);
    }
    void poll();
    return () => { active = false; ++blotterGen.current; window.clearTimeout(timer); };
  }, [page, market]);

  useEffect(() => {
    if (page !== "desk") return;
    const timer = window.setInterval(() => {
      if (!document.hidden && !symbolLoading && !pendingSearch.current) void loadSymbol(market, symbol, interval, { quiet: true });
    }, 60000);
    return () => window.clearInterval(timer);
  }, [page, market, symbol, interval, symbolLoading, symbolError]);

  async function onSearch(event: FormEvent) {
    event.preventDefault();
    if (submitting || symbolLoading || !query.trim()) return;
    pendingSearch.current?.abort();
    const search = new AbortController();
    pendingSearch.current = search;
    const searchTimeout = window.setTimeout(() => {
      if (!search.signal.aborted) setError("标的搜索超时，请重试。");
      search.abort();
    }, 20000);
    const selection = symbolLoadGen.current;
    try {
      const hits = await api.search(market, query.trim(), search.signal);
      if (search.signal.aborted || selection !== symbolLoadGen.current || market !== viewRef.current.market) return;
      if (!hits[0]) { setError("未找到标的，请检查代码。"); return; }
      await loadSymbol(market, hits[0].symbol);
    } catch (err) {
      if (!search.signal.aborted) setError(err instanceof Error ? err.message : String(err));
    } finally {
      window.clearTimeout(searchTimeout);
      if (pendingSearch.current === search) pendingSearch.current = null;
    }
  }


  async function openWatchlistSymbol(book: string, nextSymbol: string, preset: string, period: string) {
    if (submitting) return;
    setWatchPreset(preset);
    setMarket(book); setSymbol(nextSymbol); setQuery(nextSymbol); setInterval(period);
    goPage("desk");
  }

  async function switchMarket(id: string) {
    if (submitting) return;
    setWatchPreset("");
    setMarket(id);
    const next = DEFAULT_SYMBOL[id] ?? query;
    setInterval("1d");
    const match = strategies.find((s) => s.book_id === id) ?? strategies.find((s) => !s.book_id && s.markets.includes(id));
    if (match) {
      setStrategyId(match.id);
    }
    if (page === "desk") await loadSymbol(id, next, "1d");
    else { setSymbol(next); setQuery(next); }
  }

  async function submit(side: "buy" | "sell") {
    if (!canSubmit) return;
    setSubmitting(true);
    setMessage("");
    setError("");
    try {
      const rationale = signalRationale(signals?.signals ?? [], side);
      const order = await api.placeOrder({
        market,
        symbol,
        side,
        quantity: qty,
        rationale: rationale || undefined,
      });
      if (order.status === "rejected") {
        setMessage(`Rejected: ${order.reject_reason ?? "unknown"}`);
      } else {
        setMessage(`${side.toUpperCase()} ${order.quantity} ${instrumentLabel(market, order.symbol, order.name)} @ ${fmt(order.fill_price, ui.pricePrecision)}`);
      }
      setSelectedOrder(order);
      await loadBlotter();
      await loadSymbol(market, symbol, interval, { quiet: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally { setSubmitting(false); }
  }

  async function controlRunner(action: "tick" | "toggle") {
    if (runnerBusy) return;
    setRunnerBusy(true);
    try {
      setRunner(await (action === "tick" ? api.runnerTick() : runner?.running ? api.runnerStop() : api.runnerStart()));
      await loadBlotter({ quiet: true });
    } catch (err) { setError(String(err)); }
    finally { setRunnerBusy(false); }
  }

  const state = bookState(runner, market);
  const canSubmit = canSubmitOrder({
    submitting, loading: symbolLoading, quoteError: symbolError, hasAccount: !!account,
    symbol, instrumentSymbol: instrument?.symbol, quoteSymbol: quote?.symbol, quantity: qty, last: quote?.last,
  });
  const changeClass = (quote?.change ?? 0) >= 0 ? "up" : "down";
  const estNotional = (quote?.last ?? 0) * qty * (instrument?.multiplier ?? 1);

  return (
    <div className="terminal">
      <TradeToasts items={tradeToasts} />
      <header className="topbar">
        <button className="brand" onClick={() => goPage("overview")}>QuantiT <span>模拟交易</span></button>
        <nav className="pages" aria-label="主导航">
          {areas.map(group => <button key={group.title} className={area === group ? "active" : ""}
            aria-current={area === group ? "page" : undefined}
            onClick={() => goPage(group.pages[0][0])}>{group.title}</button>)}
        </nav>
        <span className={`status-pill ${runner?.running ? "success" : "neutral"}`}>{runner ? runner.running ? "交易台调度中" : "交易台已暂停" : "连接中"}</span>
      </header>
      {area.pages.length > 1 && <nav className="subpages" aria-label={area.title}>
        {area.pages.map(([id, label]) => <button key={id} aria-current={id === page ? "page" : undefined}
          onClick={() => goPage(id)}>{label}</button>)}
      </nav>}
      {page === "strategy-paper" && <StrategyPaper />}
      {page === "us-auto" && <UsAuto />}
      {page === "hk-auto" && <HkAuto />}
      {page === "equity-lab" && <StrategyLab key="equity" kind="equity" />}
      {page === "futures" && <StrategyLab key="futures" kind="futures" />}
      {page === "round3" && <Round3 />}
      {page === "system-risk" && <SystemRisk />}
      {page === "equity-risk" && <EquityRisk />}
      {page === "factor-lab" && <FactorLab />}
      {page === "special-situations" && <SpecialSituationsPage />}
      {page === "fundamentals" && <FundamentalsPage />}
      {page === "runtime" && <RuntimeBoard onOpen={(next, book) => {
        if (next === "desk" && book) { goPage("desk"); void switchMarket(book); return; }
        if (areas.some(group => group.pages.some(([id]) => id === next))) goPage(next as Page);
      }} />}
      {page === "coverage" && <Coverage />}
      {page === "compare" && <Compare />}
      {page === "library" && <main className="overview-page">
        <h1>策略与股票池</h1>
        <TrendBooks />
        <p className="hint">查看策略规则与适用账户。运行状态请查看组合监控。</p>
        {deskLoading ? "加载策略中…" : <StrategyDesk strategies={strategies} selectedId={libraryId}
          onSelect={setLibraryId} market={strategies.find(s => s.id === libraryId)?.book_id ?? strategies[0]?.book_id ?? market} />}
      </main>}
      {error ? <div className="global-error" role="alert"><span>{error}</span><button onClick={() => setError("")} aria-label="关闭提示">×</button></div> : null}
      {page === "overview" ? <>
        <StrategyOverview markets={markets} accounts={accounts} runner={runner}
          onOpen={(id) => { goPage("desk"); void switchMarket(id); }} onResearch={() => goPage("research")} />
        <div className="runner-controls"><span>交易台调度 · 最近评估 {runner?.last_tick ? new Date(runner.last_tick.endsWith("Z") ? runner.last_tick : `${runner.last_tick}Z`).toLocaleString("zh-CN") : "—"}</span>
          <button disabled={runnerBusy || !runner} onClick={() => controlRunner("tick")}>{runnerBusy ? "处理中…" : "评估自动策略"}</button>
          <button disabled={runnerBusy || !runner} onClick={() => controlRunner("toggle")}>{runner?.running ? "暂停策略调度" : "启动策略调度"}</button></div>
      </> : null}
      {page === "history" ? <HistoryPage /> : null}
      {["overview", "history"].includes(page) && <div className="overview-page"><TrendBooks /></div>}
      {page === "indices" ? <IndicesPage /> : null}
      {page === "observatory" ? <ObservatoryPage /> : null}
      {page === "portfolio" ? <PortfolioPage /> : null}
      {page === "research" ? <CloseloopPage /> : null}
      {page === "desk" ? <>
        <div className="desk-context">
          <div className="markets" aria-label="选择策略账户">{markets.filter((m) => m.id !== "cl" && (DESK_MARKET_IDS as readonly string[]).includes(m.id)).map((m) =>
            <button key={m.id} disabled={submitting} aria-pressed={m.id === market} className={m.id === market ? "active" : ""} onClick={() => switchMarket(m.id)}>{marketUi(m.id).label}</button>)}</div>
          <form className="search" onSubmit={onSearch}><input aria-label="标的代码" disabled={submitting} value={query} onChange={(e) => { pendingSearch.current?.abort(); setQuery(e.target.value.toUpperCase()); }} placeholder="输入标的代码" />
            <button type="submit" disabled={symbolLoading || submitting || !query.trim()}>{symbolLoading ? "加载中…" : "查看行情"}</button></form>
        </div>
        <div className="book-context"><strong>{ui.label}</strong><span className={`status-pill ${state.tone}`}>{state.label}</span>
          <span>可用现金 {fmt(account?.cash)} {account?.currency}</span><span className="session">{currentMarket?.session_hours} · 延迟行情 {quote?.timestamp?.slice(0, 10)}</span>
          {state.detail ? <details className="status-detail"><summary>查看账户阻塞原因</summary><p>{state.detail}</p></details> : null}
        </div>
      </> : null}
      {page === "watchlist" ? (
        <Poly60Sg41Watchlist
          disabled={submitting}
          onOpen={openWatchlistSymbol}
        />
      ) : null}
      {page === "desk" ? (
      <main className="dashboard desk-dashboard" aria-busy={blotterLoading}>
        <ResizableCard id="chart" className="chart" loading={symbolLoading} minWidth={360} minHeight={280}>
          <div className="quote-bar">
            <div>
              <h1>{instrumentLabel(instrument?.market_id ?? market, instrument?.symbol ?? symbol, instrument?.name)}</h1>
              <p>{instrument && !usesNameCodeLabel(instrument.market_id) ? `${instrument.name} · ` : ""}{instrument?.asset_class ?? "equity"} · {instrument?.currency} · lot {instrument?.lot_size ?? "—"}{instrument?.multiplier && instrument.multiplier > 1 ? ` · ×${instrument.multiplier}` : ""}</p>
            </div>
            <div className={`last ${changeClass}`}>
              <strong>{fmt(quote?.last, ui.pricePrecision)}</strong>
              <span>
                {fmt(quote?.change, ui.pricePrecision)} ({fmt(quote?.change_pct, 2)}%)
              </span>
            </div>
            <div className="ohlc">
              <span>O {fmt(quote?.open, ui.pricePrecision)}</span>
              <span>H {fmt(quote?.high, ui.pricePrecision)}</span>
              <span>L {fmt(quote?.low, ui.pricePrecision)}</span>
              <span>Vol {fmt(quote?.volume, 0)}</span>
            </div>
            <div className="intervals">
              {symbolLoading ? <span className="spinner" aria-label="loading" /> : null}
              {(currentMarket?.intervals ?? ["1d", "1h", "5m"]).map((iv) => (
                <button
                  key={iv}
                  className={iv === interval ? "active" : ""}
                  onClick={() => {
                    setInterval(iv);
                    loadSymbol(market, symbol, iv);
                  }}
                >
                  {iv}
                </button>
              ))}
            </div>
          </div>
          {symbolError ? <details className="quote-error" open role="alert">
            <summary>{quote ? "部分数据不可用，已暂停手动下单" : "报价暂不可用，已暂停手动下单"}</summary>
            <p>{symbolError}</p><button onClick={() => void loadSymbol(market, symbol)}>重新加载</button>
          </details> : null}
          {interval === "1h" && ["us","us_book","hk","hk_theme"].includes(market) && <p className="hint">Yahoo Finance · {market.startsWith("us") ? "纽约" : "香港"}时间 · 最近已完成柱起点 {bars[bars.length-1]?.time.slice(0,16).replace("T"," ") ?? "加载中"} · 含时段边界短柱，策略信号仍按日线</p>}
          <KLineChart bars={bars} overlays={trendOverlays} crosses={trendCrosses} viewKey={market + ":" + symbol + ":" + interval} />
          <details className="trend-fold"><summary>趋势线设置</summary>
          <TrendLinePanel
            key={watchPreset || "custom"}
            barVersion={interval==="1h" ? bars[bars.length-1]?.time : undefined}
            watchPreset={watchPreset}
            market={market}
            symbol={symbol}
            interval={interval}
            onResult={(result) => {
              setTrendOverlays(result?.series ?? []);
              setTrendCrosses(result?.crosses ?? []);
            }}
          />
          </details>
          <InstrumentProfileCard market={market} symbol={symbol} />
          <ReasonBanner signals={signals?.signals ?? []} />
        </ResizableCard>

        <ResizableCard id="order" title="手动模拟下单" className="ticket" loading={symbolLoading} minWidth={240} minHeight={280}>
          <p className="hint">{ui.lotHint}{currentMarket?.t_plus ? ` · T+${currentMarket.t_plus}` : ""}</p>
          <label>
            数量
            <input type="number" min={1} value={qty} onChange={(e) => setQty(Number(e.target.value))} />
          </label>
          <p className="est">预计金额 {fmt(estNotional, ui.pricePrecision)} {account?.currency}</p>
          <p className="cash">可用现金 {fmt(account?.cash)} {account?.currency}</p>
          <div className="sides">
            <button className="buy" disabled={!canSubmit} onClick={() => submit("buy")}>{submitting ? "提交中…" : "模拟买入"}</button>
            <button className="sell" disabled={!canSubmit} onClick={() => submit("sell")}>模拟卖出</button>
          </div>
          {message ? <p className="msg">{message}</p> : null}

          <p className="hint">订单仅记入 {ui.label} 模拟账户。手续费及可成交数量由账户规则校验。</p>
          {selectedOrder ? (
            <div className="detail">
              <h3>委托 #{selectedOrder.id}</h3>
              <p>{instrumentLabel(selectedOrder.market_id, selectedOrder.symbol, selectedOrder.name)} · {ui.label}</p>
              <dl>
                <dt>状态</dt><dd>{selectedOrder.status}</dd>
                <dt>方向</dt><dd>{selectedOrder.side === "buy" ? "买入" : "卖出"}</dd>
                <dt>数量</dt><dd>{selectedOrder.quantity}</dd>
                <dt>成交价</dt><dd>{fmt(selectedOrder.fill_price, ui.pricePrecision)}</dd>
                <dt>手续费</dt><dd>{fmt(selectedOrder.commission, 4)}</dd>
                {selectedOrder.rationale ? (
                  <>
                    <dt>执行依据</dt>
                    <dd className="wrap">{selectedOrder.rationale}</dd>
                  </>
                ) : null}
                {selectedOrder.reject_reason ? (
                  <>
                    <dt>拒绝原因</dt>
                    <dd>{selectedOrder.reject_reason}</dd>
                  </>
                ) : null}
              </dl>
            </div>
          ) : null}
        </ResizableCard>

        <TrendBooks />
        <div className="desk-tabs">
          {([
            ["blotter", "账户记录"],
            ["strategies", "策略说明"],
            ["notes", "研究笔记"],
            ["news", "新闻与政策"],
          ] as const).map(([id, label]) => (
            <button key={id} className={desk === id ? "active" : ""} onClick={() => setDesk(id)}>
              {label}
            </button>
          ))}
        </div>

        {desk === "blotter" ? <BookLedger key={market} market={market} positions={positions} trades={trades} orders={orders}
          onSymbol={(next) => { if (!submitting) void loadSymbol(market, next); }} onOrder={setSelectedOrder} /> : null}
        {desk === "strategies" ? (
          <ResizableCard id="strategies" title="策略说明" className="wide" loading={deskLoading} minWidth={360} minHeight={220}>
            <StrategyDesk
              strategies={strategies.filter((s) => s.book_id ? s.book_id === market : s.markets.includes(market))}
              selectedId={strategyId}
              onSelect={setStrategyId}
              market={market}
            />
          </ResizableCard>
        ) : null}
        {desk === "notes" ? (
          <ResizableCard id="notes" title="研究笔记" className="wide" loading={deskLoading} minWidth={360} minHeight={220}>
            <NotesBoard
              notes={notes}
              market={market}
              symbol={instrumentLabel(instrument?.market_id ?? market, symbol, instrument?.name)}
              onAdd={async (body, tagSymbol) => {
                await api.addNote({
                  body,
                  market_id: tagSymbol ? market : null,
                  symbol: tagSymbol ? symbol : null,
                });
                setNotes(await api.notes());
              }}
              onDelete={async (id) => {
                await api.deleteNote(id);
                setNotes(await api.notes());
              }}
            />
          </ResizableCard>
        ) : null}
        {desk === "news" ? (
          <ResizableCard id="news-policy" title="新闻与政策" className="wide" minWidth={360} minHeight={280}>
            <NewsPolicyBoard />
          </ResizableCard>
        ) : null}
      </main>
      ) : null}
    </div>
  );
}
