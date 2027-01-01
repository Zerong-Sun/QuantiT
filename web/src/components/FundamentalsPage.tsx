import { useEffect, useState } from "react";
import { assertJsonResponse } from "../jsonResponse";
import "./fundamentals.css";

type Filing = {
  form?: string;
  period?: string | null;
  filing_date?: string | null;
  accession?: string;
  edgar_url?: string;
};
type Snapshot = {
  ticker: string;
  company: string;
  source?: string;
  periods: string[];
  filing: Filing;
  income: Record<string, (number | null)[]>;
  balance: Record<string, (number | null)[]>;
  cashflow: Record<string, (number | null)[]>;
  thirteenf?: { form: string; filing_date: string; edgar_url: string }[];
  insiders?: { form: string; filing_date: string; edgar_url: string }[];
  notes?: string[];
};
type View = {
  snapshot: Snapshot | null;
  dcf: {
    ok?: boolean;
    error?: string;
    wacc?: number | null;
    implied_price?: number | null;
    enterprise_value?: number | null;
    equity_value?: number | null;
    tv_share_of_ev?: number | null;
    market_price_note?: string;
  } | null;
  earnings: {
    consensus_note?: string;
    rows?: { label: string; latest_actual: number | null; prior_actual: number | null; yoy: number | null; consensus: number | null }[];
  } | null;
  audit: { ok?: boolean; bs_balanced?: boolean; cash_tied?: boolean; findings?: { issue: string }[] } | null;
  checklist: {
    note?: string;
    bull?: { id: string; label: string; pass: boolean }[];
    bear?: { id: string; label: string; flag: boolean }[];
    factor_catalog?: { href: string; label: string; note: string };
  } | null;
  empty_reason?: string | null;
  note?: string;
  attribution?: string;
  greeks_note?: string;
  error?: string;
  connections?: Record<string, string>;
};

const READ_ONLY = "仅供基本面与估值研究，不触发模拟或实盘交易，不改晋级参数，不写入模拟账户。";
const EMPTY = "尚未载入官方财报。空库不会补造报表或一致预期。";

const num = (value: number | null | undefined, digits = 2) =>
  value == null || Number.isNaN(value) ? "—" : value.toLocaleString("zh-CN", { maximumFractionDigits: digits });

async function readJson(url: string, init?: RequestInit) {
  const response = await fetch(url, init);
  const text = await response.text();
  assertJsonResponse(response.headers.get("content-type"), text);
  if (!response.ok) throw new Error(`读取失败（${response.status}）`);
  return JSON.parse(text);
}

function StatementTable({ title, periods, rows }: { title: string; periods: string[]; rows: [string, (number | null)[] | undefined][] }) {
  return (
    <section className="fund-card">
      <h2>{title}</h2>
      <div className="fund-table-wrap">
        <table>
          <thead>
            <tr>
              <th>科目</th>
              {periods.map((period) => <th key={period}>{period}</th>)}
            </tr>
          </thead>
          <tbody>
            {rows.map(([label, values]) => (
              <tr key={label}>
                <td>{label}</td>
                {periods.map((period, i) => <td key={period}>{num(values?.[i] ?? null)}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

export function FundamentalsPage() {
  const [ticker, setTicker] = useState("AAPL");
  const [view, setView] = useState<View | null>(null);
  const [list, setList] = useState<{ ticker: string; company: string; form: string }[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [observeMarket, setObserveMarket] = useState("CN");
  const [observeSymbol, setObserveSymbol] = useState("600519");
  const [observeNote, setObserveNote] = useState("");

  async function loadList() {
    const payload = await readJson("/api/v1/fundamentals");
    setList(payload.items || []);
  }

  async function loadTicker(next = ticker) {
    const payload = await readJson(`/api/v1/fundamentals/${encodeURIComponent(next.trim().toUpperCase())}`) as View;
    setView(payload);
    setError(payload.error || "");
  }

  useEffect(() => {
    void loadList().catch((err) => setError(err instanceof Error ? err.message : String(err)));
    void loadTicker("AAPL").catch((err) => setError(err instanceof Error ? err.message : String(err)));
  }, []);

  const snap = view?.snapshot ?? null;
  const filing = snap?.filing;

  return (
    <main className="overview-page fundamentals-page">
      <div className="page-heading">
        <div>
          <p className="eyebrow">FUNDAMENTALS</p>
          <h1>基本面估值</h1>
          <p>读取最新官方 10-K/10-Q，展示三表、公式驱动估值工作簿和勾稽结果。共识预期没有免费来源时留空。</p>
        </div>
        <span className="status-pill neutral">{snap ? `${snap.ticker} · ${filing?.form || "—"}` : "尚未载入"}</span>
      </div>
      <p className="fund-readonly" role="note">{view?.note || READ_ONLY}</p>
      {error ? <p role="alert" className="history-notice">{error}</p> : null}

      <form className="fund-toolbar" onSubmit={(event) => {
        event.preventDefault();
        setBusy(true);
        void readJson(`/api/v1/fundamentals/refresh?ticker=${encodeURIComponent(ticker.trim().toUpperCase())}`, { method: "POST" })
          .then((payload: View) => {
            setView(payload);
            setError(payload.error || "");
            return loadList();
          })
          .catch((err) => setError(err instanceof Error ? err.message : String(err)))
          .finally(() => setBusy(false));
      }}>
        <label>
          美股代码
          <input aria-label="美股代码" value={ticker} onChange={(e) => setTicker(e.target.value.toUpperCase())} />
        </label>
        <button disabled={busy} type="submit">{busy ? "读取中…" : "读取最新申报"}</button>
        <button type="button" onClick={() => { void loadTicker().catch((err) => setError(err instanceof Error ? err.message : String(err))); }}>查看本地库</button>
        {snap ? <a href={`/api/v1/fundamentals/${snap.ticker}/workbook`}>下载公式工作簿</a> : null}
      </form>

      {!snap ? (
        <section className="fund-banner empty" aria-label="空状态">
          <h2>尚未载入官方财报</h2>
          <p>{view?.empty_reason || EMPTY}</p>
        </section>
      ) : (
        <>
          <section className="fund-banner" aria-label="申报身份">
            <p className="eyebrow">申报身份</p>
            <h2>{snap.company || snap.ticker}</h2>
            <p>{filing?.form} · 所属期 {filing?.period || "—"} · 申报日 {filing?.filing_date || "—"} · 来源 {snap.source}</p>
            {filing?.edgar_url ? <a href={filing.edgar_url} target="_blank" rel="noreferrer">打开 EDGAR 原文</a> : <p>缺少 EDGAR 链接，不补造原文。</p>}
          </section>

          <StatementTable title="利润表" periods={snap.periods} rows={[
            ["收入", snap.income.revenue],
            ["营业成本", snap.income.cogs],
            ["经营费用", snap.income.opex],
            ["折旧摊销", snap.income.da],
            ["利息", snap.income.interest],
            ["所得税", snap.income.tax],
            ["净利润", snap.income.net_income],
          ]} />
          <StatementTable title="资产负债表" periods={snap.periods} rows={[
            ["现金", snap.balance.cash],
            ["应收", snap.balance.receivables],
            ["存货", snap.balance.inventory],
            ["固定资产", snap.balance.ppe],
            ["其他非流动资产", snap.balance.other_noncurrent_assets],
            ["长期债务", snap.balance.long_term_debt],
            ["股东权益", snap.balance.equity],
          ]} />
          <StatementTable title="现金流量表" periods={snap.periods} rows={[
            ["经营现金流", snap.cashflow.cfo],
            ["资本开支", snap.cashflow.capex],
            ["投资现金流", snap.cashflow.cfi],
            ["筹资现金流", snap.cashflow.cff],
          ]} />

          <section className="fund-card">
            <h2>现金流折现</h2>
            {view?.dcf?.ok ? (
              <p>
                WACC {num((view.dcf.wacc ?? 0) * 100)}% · 企业价值 {num(view.dcf.enterprise_value)} ·
                股权价值 {num(view.dcf.equity_value)} · 隐含价格 {num(view.dcf.implied_price)} ·
                终值占比 {view.dcf.tv_share_of_ev == null ? "—" : `${num(view.dcf.tv_share_of_ev * 100)}%`}
              </p>
            ) : <p>{view?.dcf?.error || "尚未计算。"}</p>}
            <p className="hint">{view?.dcf?.market_price_note}</p>
            <p className="hint">工作簿中的预测、WACC、终值和敏感性都是公式，不是写死的计算结果。</p>
          </section>

          <section className="fund-card">
            <h2>盈利对照</h2>
            <p>{view?.earnings?.consensus_note}</p>
            <ul>
              {(view?.earnings?.rows || []).map((row) => (
                <li key={row.label}>
                  {row.label}：最新 {num(row.latest_actual)} · 上年 {num(row.prior_actual)} · 同比 {row.yoy == null ? "—" : `${num(row.yoy * 100)}%`} · 共识 {row.consensus == null ? "未取得" : num(row.consensus)}
                </li>
              ))}
            </ul>
          </section>

          <section className="fund-card">
            <h2>审计勾稽</h2>
            <p>资产负债平衡 {view?.audit?.bs_balanced ? "通过" : "未通过"} · 现金勾稽 {view?.audit?.cash_tied ? "通过" : "未通过"}</p>
            <ul>
              {(view?.audit?.findings || []).map((item, i) => <li key={i}>{item.issue}</li>)}
            </ul>
          </section>

          <section className="fund-card">
            <h2>正反清单</h2>
            <p>{view?.checklist?.note}</p>
            <div className="fund-check-grid">
              <div>
                <h3>多方核对</h3>
                <ul>{(view?.checklist?.bull || []).map((item) => <li key={item.id}>{item.pass ? "通过" : "未过"} · {item.label}</li>)}</ul>
              </div>
              <div>
                <h3>反方挑刺</h3>
                <ul>{(view?.checklist?.bear || []).map((item) => <li key={item.id}>{item.flag ? "提示" : "未见"} · {item.label}</li>)}</ul>
              </div>
            </div>
            <p className="hint">{view?.checklist?.factor_catalog?.note} <a href="/factor-lab">打开因子研究室</a></p>
          </section>

          <section className="fund-card">
            <h2>13F 与内部人申报</h2>
            <p>只列最近申报身份。没有解析结果时不补造持仓。</p>
            <ul>
              {(snap.thirteenf || []).map((item) => (
                <li key={item.edgar_url || item.filing_date}>{item.form} · {item.filing_date} · {item.edgar_url ? <a href={item.edgar_url} target="_blank" rel="noreferrer">EDGAR</a> : "无链接"}</li>
              ))}
              {(snap.insiders || []).map((item) => (
                <li key={item.edgar_url || item.filing_date}>{item.form} · {item.filing_date} · {item.edgar_url ? <a href={item.edgar_url} target="_blank" rel="noreferrer">EDGAR</a> : "无链接"}</li>
              ))}
            </ul>
          </section>
        </>
      )}

      <section className="fund-card">
        <h2>与现有模块的衔接</h2>
        <ul>
          <li>特殊情形雷达使用同一套 SEC 身份与只读原则。<a href="/special-situations">打开特殊情形</a></li>
          <li>因子与公司资料仍走因子研究室和交易台资料卡，本页不改因子目录。</li>
          <li>{view?.greeks_note || "衍生品继续使用本机 greeks。"}</li>
          <li>已归档代码：{list.map((item) => item.ticker).join("、") || "无"}</li>
        </ul>
        <p className="hint">{view?.attribution}</p>
      </section>

      <section className="fund-card">
        <h2>A 股 / 港股观察</h2>
        <p>仅在本机已安装 AKShare 时读取免费报表摘要，不进入美股估值，也不作为核心依赖。</p>
        <div className="fund-toolbar">
          <label>
            市场
            <select aria-label="观察市场" value={observeMarket} onChange={(e) => setObserveMarket(e.target.value)}>
              <option value="CN">A 股</option>
              <option value="HK">港股</option>
            </select>
          </label>
          <label>
            代码
            <input aria-label="观察代码" value={observeSymbol} onChange={(e) => setObserveSymbol(e.target.value)} />
          </label>
          <button type="button" onClick={() => {
            void readJson(`/api/v1/fundamentals/observe?market=${observeMarket}&symbol=${encodeURIComponent(observeSymbol)}`)
              .then((payload) => setObserveNote(payload.error || payload.note || `已读取 ${payload.rows?.length || 0} 行`))
              .catch((err) => setObserveNote(err instanceof Error ? err.message : String(err)));
          }}>读取观察</button>
        </div>
        {observeNote ? <p>{observeNote}</p> : null}
      </section>
    </main>
  );
}
