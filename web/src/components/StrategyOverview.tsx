import { ModelSignals } from "./ModelSignals";
import { usePaperReport } from "./usePaperReport";
import type { Account, Market, Runner, CloseloopStatus } from "../types";
import { marketUi } from "../markets/config";

export function bookState(runner: Runner | null, id: string) {
  const paused = runner?.paused_strategies?.[id];
  if (paused) return { label: "策略已停用", tone: "neutral", detail: paused };
  const recovery = runner?.recovery?.[id];
  const current = runner?.books?.[id];
  if (recovery && recovery.status !== "complete")
    return { label: "恢复阻塞", tone: "warning", detail: recovery.detail };
  if (current?.state === "error" || current?.state === "blocked")
    return { label: "需要检查", tone: "warning", detail: current.error };
  if (!runner) return { label: "等待连接", tone: "neutral", detail: null };
  if (!runner.auto_books?.includes(id)) return { label: "手动评估", tone: "neutral", detail: null };
  if (!runner.running) return { label: "已暂停", tone: "neutral", detail: null };
  if (current?.state === "evaluating") return { label: "评估中", tone: "neutral", detail: null };
  if (current?.state === "evaluated") return { label: "自动运行", tone: "success", detail: null };
  return { label: "等待评估", tone: "neutral", detail: null };
}

const descriptions: Record<string, string> = {
  us: "质量股票池 · 趋势与波动率控制",
  us_book: "均线 / RSI · 期权附加模块",
  hk: "港股质量组合 · 趋势配置",
  hk_theme: "主题评分轮动 · 附加轮证用均线 / RSI，独立于 AA",
  cn: "A 股经营韧性 · 区间波段",
  cn_etf: "行业 ETF · 归档账户，仅手动管理",
};

export function StrategyOverview({ markets, accounts, runner, onOpen, onResearch }: {
  markets: Market[]; accounts: Account[]; runner: Runner | null;
  onOpen: (id: string) => void; onResearch: () => void;
}) {
  const loop = usePaperReport<CloseloopStatus>("closeloop/status");
  const books = markets.filter((m) => m.id !== "cl");
  const blocked = books.filter((b) => bookState(runner, b.id).tone === "warning").length;
  const complete = books.filter((b) => runner?.recovery?.[b.id]?.status === "complete").length;
  return <main className="overview-page">
    <div className="page-heading">
      <div><p className="eyebrow">独立模拟 · 信号与计划</p><h1>运行总览</h1>
        <p>港美多空和轮证盘中只预览，收盘确认计划，下一交易日开盘模拟成交。</p></div>
      <span className="environment-label">按账户独立记账 · 未连接券商</span>
    </div>
    <ModelSignals />
    <div className="section-heading"><h2>交易台 · 策略账户</h2><span>下方调度只管理交易台，不影响上方独立模拟</span></div>
    <div className="overview-metrics">
      <div><span>交易台账户</span><strong>{books.length || "—"}</strong><small>自动调度 {runner?.auto_books?.length ?? "—"} · 已评估 {runner ? Object.values(runner.books ?? {}).filter(b => b.state === "evaluated").length : "—"}</small></div>
      <div><span>历史恢复完成</span><strong>{runner ? complete : "—"}</strong><small>按各市场完整交易日补跑</small></div>
      <div><span>需要检查</span><strong className={blocked ? "warning-text" : ""}>{runner ? blocked : "—"}</strong><small>阻塞账户不影响其他策略</small></div>
    </div>

    {!books.length ? <p className="empty">正在连接策略账户…</p> : null}
    <div className="strategy-grid">
      {books.map((book) => {
        const state = bookState(runner, book.id);
        const account = accounts.find((a) => a.market_id === book.id);
        const recovery = runner?.recovery?.[book.id];
        return <article className="strategy-card" key={book.id}>
          <div className="strategy-card-top"><span className="book-number">{!runner ? "—" : runner.paused_strategies?.[book.id] ? "归档" : runner.auto_books?.includes(book.id) ? "自动调度" : "手动评估"}</span>
            <span className={`status-pill ${state.tone}`}>{state.label}</span></div>
          <h3>{marketUi(book.id).label}</h3><p>{descriptions[book.id]}</p>
          <div className="book-cash"><span>可用现金 · {book.currency}</span>
            <strong>{account?.cash.toLocaleString("zh-CN", { maximumFractionDigits: 2, minimumFractionDigits: 2 }) ?? "—"}</strong></div>
          <div className="recovery-line">{recovery
            ? `${recovery.status === "complete" ? "历史补跑至" : "历史恢复阻塞于"} ${recovery.day}`
            : "尚无历史恢复记录"}</div>
          {state.detail ? <details className="status-detail"><summary>查看状态说明</summary><p>{state.detail}</p></details> : null}
          <button className="open-book" onClick={() => onOpen(book.id)} aria-label={`打开${marketUi(book.id).label}`}>进入工作台 <span aria-hidden="true">↗</span></button>
        </article>;
      })}
    </div>
    <aside className="research-link"><div><h2>因子与模型研究</h2><p>Alpha101 · {loop.error ? "状态读取失败" : !loop.data ? "等待连接" : loop.data.running ? "研究循环运行中" : "研究循环已暂停"} · {loop.data?.can_trade ? "可模拟交易" : "仅研究"}</p></div>
      <button onClick={onResearch}>打开研究空间 →</button></aside>
  </main>;
}
