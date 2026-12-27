import { useEffect, useMemo, useState } from "react";
import { assertJsonResponse } from "../jsonResponse";
import "./specialSituations.css";

type Category = "odd_lot" | "merger_arb" | "forced_selling";
type Status = "candidate" | "watching" | "expired" | "rejected";
type Audit = {
  q1_market_price: string;
  q2_valuation_basis: string;
  q3_why_spread_persists: string;
  q4_catalyst_timeline: string;
  q5_downside_if_wrong: string;
  q6_falsifying_evidence: string;
};
type Opportunity = {
  id: string;
  scan_date: string;
  category: Category;
  ticker: string;
  company: string;
  filing_type: string;
  filing_date: string | null;
  source_url: string;
  deadline: string | null;
  expected_close: string | null;
  market_price: number | null;
  offer_or_target_price: number | null;
  gross_spread_pct: number | null;
  estimated_friction_usd: number | null;
  net_spread_pct: number | null;
  net_spread_note: string;
  status: Status;
  is_daily_pick: boolean;
  audit: Audit;
};
type Payload = {
  scan_date: string | null;
  daily_pick: Opportunity | null;
  empty_reason: string | null;
  opportunities: Opportunity[];
  total: number;
  last_scan_at: string | null;
  note?: string;
  empty_day_note?: string;
  error?: string | null;
};

const CATEGORY_LABEL: Record<Category, string> = {
  odd_lot: "零股套利",
  merger_arb: "并购套利",
  forced_selling: "被迫抛售",
};
const STATUS_LABEL: Record<Status, string> = {
  candidate: "候选",
  watching: "观察",
  expired: "已到期",
  rejected: "未入选",
};
const AUDIT_LABELS: [keyof Audit, string][] = [
  ["q1_market_price", "1. 市场现在给出什么价格？"],
  ["q2_valuation_basis", "2. 合约或估值依据是什么？"],
  ["q3_why_spread_persists", "3. 为什么价差还没有被抹平？"],
  ["q4_catalyst_timeline", "4. 什么事件或日期会迫使收敛？"],
  ["q5_downside_if_wrong", "5. 如果判断错误，下行有多大？"],
  ["q6_falsifying_evidence", "6. 有没有能直接证伪的原文条款？"],
];
const EMPTY_NOTE = "今日未发现满足硬条件的机会，禁止硬凑";
const READ_ONLY = "仅供事件研究与人工核验，不触发模拟或实盘交易，不改晋级参数";

const num = (value: number | null | undefined, digits = 2) =>
  value == null || Number.isNaN(value) ? "—" : value.toLocaleString("zh-CN", { maximumFractionDigits: digits });

export function SpecialSituationsPage() {
  const [data, setData] = useState<Payload | null>(null);
  const [error, setError] = useState("");
  const [category, setCategory] = useState("");
  const [status, setStatus] = useState("");
  const [openId, setOpenId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function load() {
    const params = new URLSearchParams();
    if (category) params.set("category", category);
    if (status) params.set("status", status);
    const response = await fetch(`/api/v1/special-situations?${params}`);
    const text = await response.text();
    assertJsonResponse(response.headers.get("content-type"), text);
    if (!response.ok) throw new Error(`读取失败（${response.status}）`);
    const payload = JSON.parse(text) as Payload;
    setData(payload);
    setError(payload.error || "");
  }

  useEffect(() => {
    void load().catch((err) => setError(err instanceof Error ? err.message : String(err)));
  }, [category, status]);

  const items = data?.opportunities ?? [];
  const pick = data?.daily_pick ?? null;
  const emptyText = data?.empty_reason || data?.empty_day_note || EMPTY_NOTE;
  const heading = useMemo(() => data?.scan_date ? `扫描日 ${data.scan_date}` : "尚未扫描", [data?.scan_date]);

  return (
    <main className="overview-page special-situations-page">
      <div className="page-heading">
        <div>
          <p className="eyebrow">SPECIAL SITUATIONS</p>
          <h1>特殊情形</h1>
          <p>只跟踪有合同或登记文件支撑的零股要约、并购交割和被迫抛售。模糊的基本面或宏观错价不进入本页。</p>
        </div>
        <span className="status-pill neutral">{heading}</span>
      </div>
      <p className="special-readonly" role="note">{data?.note || READ_ONLY}</p>
      {error ? <p role="alert" className="history-notice">{error}</p> : null}

      <section className={`special-banner ${pick ? "has-pick" : "empty"}`} aria-label="每日首选">
        {pick ? (
          <>
            <p className="eyebrow">今日首选</p>
            <h2>{pick.ticker} · {pick.company}</h2>
            <p>{CATEGORY_LABEL[pick.category]} · {pick.filing_type} · 截止 {pick.deadline || pick.expected_close || "—"}</p>
            <p>{pick.net_spread_note}</p>
            {/^https:\/\/(www\.)?sec\.gov\//.test(pick.source_url) ? (
              <a href={pick.source_url} target="_blank" rel="noreferrer">打开 SEC 原文</a>
            ) : null}
          </>
        ) : (
          <>
            <p className="eyebrow">今日首选</p>
            <h2>今日无合格机会</h2>
            <p>{emptyText}</p>
          </>
        )}
      </section>

      <div className="special-toolbar">
        <label>
          类别
          <select aria-label="类别" value={category} onChange={(e) => setCategory(e.target.value)}>
            <option value="">全部</option>
            <option value="odd_lot">零股套利</option>
            <option value="merger_arb">并购套利</option>
            <option value="forced_selling">被迫抛售</option>
          </select>
        </label>
        <label>
          状态
          <select aria-label="状态" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">全部</option>
            <option value="candidate">候选</option>
            <option value="watching">观察</option>
            <option value="expired">已到期</option>
            <option value="rejected">未入选</option>
          </select>
        </label>
        <button disabled={busy} onClick={() => {
          setBusy(true);
          void fetch("/api/v1/special-situations/refresh", { method: "POST" })
            .then(() => load())
            .catch((err) => setError(err instanceof Error ? err.message : String(err)))
            .finally(() => setBusy(false));
        }}>{busy ? "扫描中…" : "刷新扫描"}</button>
      </div>

      <div className="special-list">
        {items.map((item) => {
          const open = openId === item.id;
          return (
            <article key={item.id} className={item.is_daily_pick ? "daily" : ""}>
              <button className="special-card-toggle" aria-expanded={open} onClick={() => setOpenId(open ? null : item.id)}>
                <span className="special-badges">
                  <span className={`special-badge category-${item.category}`}>{CATEGORY_LABEL[item.category]}</span>
                  <span className="special-badge">{STATUS_LABEL[item.status]}</span>
                  {item.is_daily_pick ? <span className="special-badge pick">今日首选</span> : null}
                </span>
                <strong>{item.ticker || "—"} · {item.company || "未名公司"}</strong>
                <span className="special-metrics">
                  市价 {num(item.market_price)} · 合约价 {num(item.offer_or_target_price)} ·
                  毛价差 {item.gross_spread_pct == null ? "—" : `${num(item.gross_spread_pct)}%`} ·
                  摩擦 {num(item.estimated_friction_usd)} 美元 · 截止 {item.deadline || item.expected_close || "—"}
                </span>
              </button>
              {open ? (
                <div className="special-detail">
                  <p>
                    文件 {item.filing_type} · {item.filing_date || "—"} ·{" "}
                    {/^https:\/\/(www\.)?sec\.gov\//.test(item.source_url)
                      ? <a href={item.source_url} target="_blank" rel="noreferrer">SEC 原文</a>
                      : "缺少可核验原文链接"}
                  </p>
                  <p>{item.net_spread_note}</p>
                  <dl>
                    {AUDIT_LABELS.map(([key, label]) => (
                      <div key={key}>
                        <dt>{label}</dt>
                        <dd>{item.audit?.[key] || "—"}</dd>
                      </div>
                    ))}
                  </dl>
                </div>
              ) : null}
            </article>
          );
        })}
        {data && items.length === 0 ? <p className="hint">当前筛选下没有记录。空列表不会补造机会。</p> : null}
        {!data && !error ? <p role="status">正在读取特殊情形库…</p> : null}
      </div>
    </main>
  );
}
