import { useEffect, useState } from "react";
import { TrendBooks } from "./TrendBooks";
import { api } from "../api";
import { BarChart, DonutChart, colorAt } from "./AllocationCharts";
import { ResizableCard } from "./ResizableCard";
import { marketUi } from "../markets/config";
import { instrumentLabel } from "../markets/display";
import type { PortfolioBook, PortfolioOverview } from "../types";

function fmt(n: number | null | undefined, digits = 2): string {
  if (n === null || n === undefined || Number.isNaN(n)) {
    return "—";
  }
  return n.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function pnlClass(n: number | null | undefined): string {
  if (n === null || n === undefined || n === 0) {
    return "";
  }
  return n > 0 ? "up" : "down";
}

export function PortfolioPage() {
  const [data, setData] = useState<PortfolioOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [market, setMarket] = useState("us");

  useEffect(() => {
    let active = true;
    let timer: number;
    let request: AbortController | undefined;
    async function refresh() {
      if (!active || request || document.hidden) return;
      window.clearTimeout(timer);
      const ctrl = new AbortController();
      request = ctrl;
      const timeout = window.setTimeout(() => ctrl.abort(), 25000);
      try {
        const next = await api.portfolio(ctrl.signal);
        if (!active) return;
        setData(next);
        setMarket(prev => next.books.some(b => b.market_id === prev) ? prev : next.books[0]?.market_id ?? "us");
        setError("");
      } catch (err) {
        if (active) setError(ctrl.signal.aborted ? "持仓数据加载超时，将自动重试。" : String(err));
      } finally {
        window.clearTimeout(timeout);
        request = undefined;
        if (active) {
          setLoading(false);
          timer = window.setTimeout(refresh, ctrl.signal.aborted ? 5000 : 60000);
        }
      }
    }
    document.addEventListener("visibilitychange", refresh);
    void refresh();
    return () => {
      active = false;
      request?.abort();
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, []);

  const book: PortfolioBook | undefined = data?.books.find((b) => b.market_id === market) ?? data?.books[0];
  const rows = (data?.positions ?? []).filter((p) => p.market_id === (book?.market_id ?? market));
  const slices = rows
    .filter((p) => p.market_value > 0)
    .map((p, i) => ({
      label: instrumentLabel(p.market_id, p.symbol, p.name),
      value: p.market_value,
      color: colorAt(i),
    }));
  const classSlices = Object.values(
    rows.reduce<Record<string, { label: string; value: number; color: string }>>((acc, p, i) => {
      if (p.market_value <= 0) {
        return acc;
      }
      const key = p.asset_class;
      if (!acc[key]) {
        acc[key] = { label: key, value: 0, color: colorAt(i + 4) };
      }
      acc[key].value += p.market_value;
      return acc;
    }, {}),
  );

  return (
    <main className="dashboard portfolio-dashboard">
      <div className="page-heading"><div><p className="eyebrow">PORTFOLIO</p><h1>资产组合</h1><p>按独立账户查看净值、盈亏与持仓分布。</p></div></div>
      <TrendBooks />
      <div className="desk-tabs">
        {(data?.books ?? []).map((b) => (
          <button key={b.market_id} className={b.market_id === book?.market_id ? "active" : ""} onClick={() => setMarket(b.market_id)}>
            {marketUi(b.market_id).label} · {b.currency}
          </button>
        ))}
      </div>

      <ResizableCard id="pf-summary" title="账户概况" className="wide" loading={loading} minWidth={360} minHeight={160}>
        {book ? (
          <div className="metric-grid">
            <div className="metric">
              <span>持仓价值</span>
              <strong>{fmt(book.invested, 0)} {book.currency}</strong>
            </div>
            <div className="metric">
              <span>现金</span>
              <strong>{fmt(book.cash, 0)} {book.currency}</strong>
            </div>
            <div className="metric">
              <span>净值</span>
              <strong>{fmt(book.equity, 0)} {book.currency}</strong>
            </div>
            <div className="metric">
              <span>累计盈亏</span>
              <strong className={pnlClass(book.total_pnl)}>{fmt(book.total_pnl)} {book.currency}</strong>
            </div>
            <div className="metric">
              <span>日盈亏</span>
              <strong className={pnlClass(book.day_pnl)}>{fmt(book.day_pnl)} {book.currency}</strong>
            </div>
            <div className="metric">
              <span>周盈亏</span>
              <strong className={pnlClass(book.week_pnl)}>{fmt(book.week_pnl)} {book.currency}</strong>
            </div>
            <div className="metric">
              <span>月盈亏</span>
              <strong className={pnlClass(book.month_pnl)}>{fmt(book.month_pnl)} {book.currency}</strong>
            </div>
          </div>
        ) : (
          <p className="empty">{loading ? "正在核对本地持仓和价格…" : "暂无账户数据。"}</p>
        )}
        {error ? <p className="banner error">{error}</p> : null}
        {book?.valuation_complete === false ? (
          <p className="banner error">
            缺少有效行情：{book.unpriced_symbols?.join(", ")}。净值含成本估值，盈亏暂不可用。
          </p>
        ) : null}
        {data?.asof ? <p className="hint asof">报表生成 {data.asof.replace("T", " ").slice(0, 19)} UTC · 最近买入 {book?.last_buy?.slice(0, 10) ?? "—"} · 最近卖出 {book?.last_sell?.slice(0, 10) ?? "—"}（UTC）</p> : null}
      </ResizableCard>

      <ResizableCard id="pf-donut" title="持仓分布" className="pane" loading={loading} minWidth={280} minHeight={240}>
        <DonutChart slices={slices} empty="暂无持仓。" />
      </ResizableCard>

      <ResizableCard id="pf-class" title="资产类别" className="pane" loading={loading} minWidth={240} minHeight={240}>
        <DonutChart slices={classSlices} empty="暂无持仓。" />
      </ResizableCard>

      <ResizableCard id="pf-bars" title="持仓市值" className="pane" loading={loading} minWidth={280} minHeight={240}>
        <BarChart slices={slices} empty="暂无持仓。" />
      </ResizableCard>

      <ResizableCard id="pf-table" title="持仓明细" className="wide" loading={loading} minWidth={360} minHeight={220}>
        <table>
          <thead>
            <tr>
              <th>标的</th>
              <th>数量</th>
              <th>估值价</th><th>估值日</th>
              <th>均价</th>
              <th>市值</th>
              <th>占比</th>
              <th>未实现盈亏</th>
              <th>日盈亏</th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 ? (
              <tr><td colSpan={9}>暂无持仓</td></tr>
            ) : rows.map((p) => (
              <tr key={`${p.market_id}-${p.symbol}`}>
                <td>{instrumentLabel(p.market_id, p.symbol, p.name)}</td>
                <td>{p.quantity}</td>
                <td>{fmt(p.last)}</td><td>{p.mark_day ?? "成本估值"}</td>
                <td>{fmt(p.avg_cost)}</td>
                <td>{fmt(p.market_value, 0)}</td>
                <td>{(p.weight * 100).toFixed(1)}%</td>
                <td className={pnlClass(p.unrealized)}>{fmt(p.unrealized)}</td>
                <td className={pnlClass(p.day_pnl)}>{fmt(p.day_pnl)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </ResizableCard>
    </main>
  );
}
