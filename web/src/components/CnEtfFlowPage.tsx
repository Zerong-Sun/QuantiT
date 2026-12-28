import { useEffect, useState } from "react";
import { assertJsonResponse } from "../jsonResponse";
import "./cnEtfFlow.css";

type Behavior = "defense" | "accumulation" | "reduction" | "rotation" | "normal";
type EtfRow = {
  code: string;
  name: string;
  manager: string;
  index_group: string;
  flow_yi: number | null;
  sync_flag: boolean;
  sync_side: "buy" | "sell" | "none";
  missing: boolean;
};
type Day = {
  trade_date: string;
  behavior_code: Behavior;
  behavior: string;
  total_flow_yi: number;
  flow_zscore: number;
  buy_mgr_cnt: number;
  buy_etf_cnt: number;
  sell_mgr_cnt: number;
  sell_etf_cnt: number;
  hs300_ret1: number | null;
  event_kept: boolean;
  cooldown_active: boolean;
  cooldown_label: string;
  summary: string;
};
type Payload = {
  synced: boolean;
  flows_known: boolean;
  empty_reason: string | null;
  latest: Day | null;
  etfs: EtfRow[];
  events: Day[];
  last_sync_at: string | null;
  last_error: string | null;
  akshare_installed: boolean;
  note?: string;
  source_note?: string;
  attribution?: string;
  error?: string | null;
  status?: string;
  thresholds?: { min_sync_managers: number; min_sync_etfs: number; manager_count: number; etf_count: number; cooldown_days: number };
};

const READ_ONLY = "只读观察 A 股宽基 ETF 的 T+1 收盘份额与净申赎。不触发模拟或实盘交易，不改 cn（durable_range_v2）或已退役 cn_etf，不写晋级参数。";
const EMPTY = "尚未同步 T+1 收盘份额。空库不会补造资金流。";

const flowText = (value: number | null | undefined) =>
  value == null || Number.isNaN(value) ? "—" : `${value > 0 ? "+" : ""}${value.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

async function readJson<T>(response: Response): Promise<T> {
  const text = await response.text();
  assertJsonResponse(response.headers.get("content-type"), text);
  if (!response.ok) throw new Error(`读取失败（${response.status}）`);
  return JSON.parse(text) as T;
}

export function CnEtfFlowPage() {
  const [data, setData] = useState<Payload | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function load() {
    const payload = await readJson<Payload>(await fetch("/api/v1/cn-etf-flow"));
    setData(payload);
    setError(payload.error || payload.last_error || "");
  }

  useEffect(() => {
    void load().catch((err) => setError(err instanceof Error ? err.message : String(err)));
  }, []);

  const latest = data?.latest ?? null;
  const tone = latest?.behavior_code ?? "empty";
  const gates = data?.thresholds;

  return (
    <main className="overview-page cn-etf-flow-page">
      <div className="page-heading">
        <div>
          <p className="eyebrow">CN ETF FLOW</p>
          <h1>宽基 ETF 资金</h1>
          <p>跟踪 10 只核心宽基在收盘后的份额变化。同步门槛是跨管理人与跨 ETF 同时放大，单日噪音不会单独成事件。</p>
        </div>
        <span className="status-pill neutral">{latest ? `交易日 ${latest.trade_date}` : "尚未同步"}</span>
      </div>
      <p className="cn-flow-readonly" role="note">{data?.note || READ_ONLY}</p>
      {error ? <p role="alert" className="history-notice">{error}</p> : null}

      <section className={`cn-flow-banner ${latest ? tone : "empty"}`} aria-label="最新分类">
        {latest ? (
          <>
            <p className="eyebrow">T+1 盘后确认</p>
            <h2>{latest.behavior}</h2>
            <p>{latest.summary}</p>
            <p className="cn-flow-metrics">
              <span>60 日 Z-score <strong>{flowText(latest.flow_zscore)}</strong></span>
              <span>合计净申赎 <strong>{flowText(latest.total_flow_yi)} 亿</strong></span>
              <span>申购同步 <strong>{latest.buy_mgr_cnt}/5 家 · {latest.buy_etf_cnt}/10 只</strong></span>
              <span>赎回同步 <strong>{latest.sell_mgr_cnt}/5 家 · {latest.sell_etf_cnt}/10 只</strong></span>
              <span>冷却 <strong>{latest.cooldown_label}</strong></span>
            </p>
          </>
        ) : (
          <>
            <p className="eyebrow">T+1 盘后确认</p>
            <h2>尚未同步 T+1 收盘份额</h2>
            <p>{data?.empty_reason || EMPTY}</p>
          </>
        )}
      </section>

      <div className="cn-flow-toolbar">
        <button disabled={busy} onClick={() => {
          setBusy(true);
          void fetch("/api/v1/cn-etf-flow/sync", { method: "POST" })
            .then((response) => readJson<Payload>(response))
            .then((payload) => {
              setData(payload);
              setError(payload.error || (payload.status === "unavailable" ? payload.last_error || "" : ""));
            })
            .catch((err) => setError(err instanceof Error ? err.message : String(err)))
            .finally(() => setBusy(false));
        }}>{busy ? "同步中…" : "同步收盘份额"}</button>
        <span className="hint">
          {gates
            ? `显著申赎 ±2 亿元；事件需至少 ${gates.min_sync_managers}/${gates.manager_count} 家或 ${gates.min_sync_etfs}/${gates.etf_count} 只，冷却 ${gates.cooldown_days} 个交易日。`
            : "同步只写入本机份额库。"}
          {data && !data.akshare_installed ? " 当前未安装 akshare，同步会保持空库。" : ""}
        </span>
      </div>

      <section aria-label="十只 ETF">
        <div className="section-heading">
          <h2>十只 ETF</h2>
          <span>{data?.flows_known ? "当日净申赎（亿元）" : "尚未计算，数字不会被补造"}</span>
        </div>
        <div className="cn-flow-table-wrap">
          <table className="cn-flow-table">
            <thead>
              <tr>
                <th>代码</th>
                <th>名称</th>
                <th>管理人</th>
                <th>指数</th>
                <th className="num">净申赎（亿元）</th>
                <th>同步</th>
              </tr>
            </thead>
            <tbody>
              {(data?.etfs ?? []).map((row) => (
                <tr key={row.code}>
                  <td>{row.code}</td>
                  <td>{row.name}</td>
                  <td>{row.manager}</td>
                  <td>{row.index_group}</td>
                  <td className={`num ${row.flow_yi != null && row.flow_yi < 0 ? "cn-flow-down" : row.flow_yi ? "cn-flow-up" : ""}`}>
                    {row.missing || row.flow_yi == null ? "—" : flowText(row.flow_yi)}
                  </td>
                  <td>
                    <span className={`cn-flow-flag ${row.sync_flag ? row.sync_side : ""}`}>
                      {row.sync_flag ? (row.sync_side === "sell" ? "赎回" : "申购") : "—"}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section aria-label="历史事件">
        <div className="section-heading">
          <h2>分类事件</h2>
          <span>非平静日；冷却期内不重复计为独立事件</span>
        </div>
        {data?.events?.length ? (
          <div className="cn-flow-events">
            {data.events.map((event) => (
              <article key={event.trade_date}>
                <time dateTime={event.trade_date}>{event.trade_date}</time>
                <strong>{event.behavior}</strong>
                <span>{flowText(event.total_flow_yi)} 亿 · Z {flowText(event.flow_zscore)} · {event.cooldown_label}</span>
              </article>
            ))}
          </div>
        ) : (
          <p className="cn-flow-readonly">还没有分类事件。</p>
        )}
      </section>
      <p className="cn-flow-source">{data?.source_note} 来源：{data?.attribution || "XH-Mushi/national-team-etf-monitor"}。</p>
    </main>
  );
}
