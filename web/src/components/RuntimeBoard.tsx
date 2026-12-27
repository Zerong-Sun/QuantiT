import { useEffect, useState } from "react";
import { assertJsonResponse } from "../jsonResponse";
import "./runtimeBoard.css";

type ReturnInfo = {
  kind: string;
  equity: number | null;
  capital: number | null;
  total_return: number | null;
  asof: string | null;
  currency: string | null;
  valuation_complete: boolean;
  note: string;
};

type StrategyRow = {
  id: string;
  name: string;
  family: string;
  role: string;
  job: string | null;
  market_condition: string;
  writes_accounts: boolean;
  runner_state?: string | null;
  cash?: number | null;
  positions?: number;
  snapshot_present?: boolean;
  return: ReturnInfo;
  page: string;
};

type Reminder = {
  id: string;
  name: string;
  times: string[];
  weekdays: string;
  related: string[];
  purpose: string;
  role: string;
  timezone: string;
  writes_accounts: boolean;
  read_only: boolean;
  return: ReturnInfo;
};

type Job = {
  id: string;
  name: string;
  writes: string;
  cadence: string;
  launchd_status: { available: boolean; state: string; detail: string };
};

type NewsItem = {
  id: string;
  title: string;
  summary: string;
  category: string;
  market: string;
  source: string;
  url: string;
  published_at: string | null;
  fetched_at: string;
};

type Payload = {
  generated_at: string;
  timezone: string;
  us_book_auto: boolean;
  runner: { connected: boolean; running: boolean | null; last_tick: string | null; auto_books: string[] };
  roles: Record<string, string>;
  jobs: Job[];
  strategies: StrategyRow[];
  reminders: Reminder[];
  news: {
    available: boolean;
    empty: boolean;
    items: NewsItem[];
    total: number;
    last_refresh_at: string | null;
    note: string;
    empty_reason: string | null;
  };
  limitations: string[];
};

const ROLE_LABEL: Record<string, string> = {
  automatic: "自动运行",
  reminder: "定时提醒",
  manual: "手动评估",
  isolated: "独立闭环",
  paused: "已停用",
};

const KIND_LABEL: Record<string, string> = {
  desk_paper: "交易台模拟",
  history_replay: "逐日回放",
  forward_paper: "独立前瞻账",
  none: "无独立收益",
};

const CATEGORY_LABEL: Record<string, string> = {
  policy: "政策",
  macro: "宏观",
  market: "市场",
  sector: "行业",
  company: "个股",
};

const MARKET_LABEL: Record<string, string> = {
  US: "美股",
  HK: "港股",
  CN: "A股",
  GLOBAL: "全球",
};

const pct = (n: number | null | undefined) =>
  n === null || n === undefined || Number.isNaN(n) ? "—" : (n * 100).toFixed(2) + "%";

const money = (n: number | null | undefined, currency: string | null | undefined) => {
  if (n === null || n === undefined || Number.isNaN(n)) return "—";
  const digits = currency === "JPY" ? 0 : 2;
  return n.toLocaleString("zh-CN", { maximumFractionDigits: digits, minimumFractionDigits: digits })
    + (currency ? " " + currency : "");
};

const stamp = (value: string | null | undefined) => {
  if (!value) return "尚无截止时间";
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
  const date = new Date(value);
  return Number.isFinite(date.getTime()) ? date.toLocaleString("zh-CN", { hour12: false }) : value;
};

export function RuntimeBoard({ onOpen }: { onOpen: (page: string, book?: string) => void }) {
  const [data, setData] = useState<Payload>();
  const [error, setError] = useState("");
  const [role, setRole] = useState("all");
  const [revision, retry] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 20000);
    setError("");
    fetch("/api/v1/runtime-status", { signal: controller.signal, cache: "no-store" })
      .then(async (response) => {
        const text = await response.text();
        assertJsonResponse(response.headers.get("content-type"), text);
        const payload = JSON.parse(text) as Payload;
        if (!response.ok) throw new Error((payload as { detail?: string }).detail || "无法读取运行状态");
        if (!Array.isArray(payload.strategies) || !Array.isArray(payload.reminders) || !payload.news) {
          throw new Error("运行状态格式不完整");
        }
        if (!controller.signal.aborted) setData(payload);
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => window.clearTimeout(timer));
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [revision]);

  const strategies = (data?.strategies ?? []).filter((row) => role === "all" || row.role === role);
  const autoCount = data?.strategies.filter((row) => row.role === "automatic").length ?? 0;
  const reminderCount = data?.reminders.length ?? 0;

  return (
    <main className="overview-page runtime-board">
      <div className="page-heading">
        <div>
          <p className="eyebrow">RUNTIME ROLES</p>
          <h1>自动运行与提醒</h1>
          <p>区分会写模拟账户或快照的自动任务，以及只读出报告的定时提醒。收益按各自账本口径展示，缺数据时如实留空。</p>
        </div>
        <span className="environment-label">只读核对 · 不改账户</span>
      </div>

      {error ? (
        <p role="alert">{error} <button onClick={() => retry((n) => n + 1)}>重试</button></p>
      ) : !data ? (
        <p role="status">正在读取运行状态…</p>
      ) : (
        <div className="rb-layout">
          <div className="rb-main">
            <div className="overview-metrics">
              <div>
                <span>自动运行条目</span>
                <strong>{autoCount}</strong>
                <small>含交易台、回放、独立多空和前瞻账</small>
              </div>
              <div>
                <span>定时提醒</span>
                <strong>{reminderCount}</strong>
                <small>{data.timezone} · 只读报告</small>
              </div>
              <div>
                <span>主调度</span>
                <strong>{data.runner.connected ? (data.runner.running ? "运行中" : "已暂停") : "未接入"}</strong>
                <small>最近评估 {stamp(data.runner.last_tick)}</small>
              </div>
            </div>

            <section className="rb-roles">
              <h2>两种角色的差别</h2>
              <div className="rb-role-grid">
                <article>
                  <h3>自动运行</h3>
                  <p>{data.roles.automatic}</p>
                </article>
                <article>
                  <h3>定时提醒</h3>
                  <p>{data.roles.reminder}</p>
                </article>
              </div>
            </section>

            <section>
              <div className="section-heading">
                <h2>本机自动任务</h2>
                <span>launchd 状态在非 macOS 环境标为未知</span>
              </div>
              <div className="rb-table" tabIndex={0} role="region" aria-label="自动任务">
                <table>
                  <thead>
                    <tr>
                      <th>任务</th>
                      <th>写入</th>
                      <th>节奏</th>
                      <th>本机调度</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.jobs.map((job) => (
                      <tr key={job.id}>
                        <td>
                          <strong>{job.name}</strong>
                          <small>{job.id}</small>
                        </td>
                        <td>{job.writes}</td>
                        <td>{job.cadence}</td>
                        <td>
                          {job.launchd_status.state === "unknown" ? "未知" : job.launchd_status.state}
                          <small>{job.launchd_status.detail}</small>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>

            <section>
              <div className="section-heading">
                <h2>策略与账户</h2>
                <label className="rb-filter">
                  角色
                  <select aria-label="按角色筛选" value={role} onChange={(e) => setRole(e.target.value)}>
                    <option value="all">全部</option>
                    <option value="automatic">自动运行</option>
                    <option value="manual">手动评估</option>
                    <option value="paused">已停用</option>
                    <option value="isolated">独立闭环</option>
                  </select>
                </label>
              </div>
              <p className="rb-caption">
                交易台默认自动账户：{data.runner.auto_books.join("、") || "—"}
                {data.us_book_auto ? " · 已打开 us_book 自动评估" : " · us_book 默认手动"}
              </p>
              <div className="rb-table" tabIndex={0} role="region" aria-label="策略运行状态">
                <table>
                  <thead>
                    <tr>
                      <th>策略</th>
                      <th>角色</th>
                      <th>适用市况</th>
                      <th>净值 / 收益</th>
                      <th>截止与估值</th>
                    </tr>
                  </thead>
                  <tbody>
                    {strategies.map((row) => (
                      <tr key={row.id}>
                        <td>
                          <button className="rb-link" onClick={() => onOpen(row.page, row.family === "desk" ? row.id : undefined)}>
                            {row.name}
                          </button>
                          <small>{row.id}{row.job ? " · " + row.job : ""}</small>
                        </td>
                        <td>
                          <span className={`status-pill ${row.role === "automatic" ? "success" : row.role === "paused" ? "warning" : "neutral"}`}>
                            {ROLE_LABEL[row.role] || row.role}
                          </span>
                          <small>{row.writes_accounts ? "会写模拟账或快照" : "不写交易台账户"}</small>
                        </td>
                        <td>{row.market_condition || "仓库未单独登记市况说明"}</td>
                        <td>
                          <strong>{money(row.return.equity, row.return.currency)}</strong>
                          <small>
                            {KIND_LABEL[row.return.kind] || row.return.kind} · {pct(row.return.total_return)}
                          </small>
                        </td>
                        <td>
                          {stamp(row.return.asof)}
                          <small>{row.return.valuation_complete ? "估值完整" : "估值不完整或缺失"}</small>
                          <small>{row.return.note}</small>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>

            <section>
              <div className="section-heading">
                <h2>定时提醒任务</h2>
                <span>只读 · 不写账户 · {data.timezone}</span>
              </div>
              <div className="rb-table" tabIndex={0} role="region" aria-label="定时提醒">
                <table>
                  <thead>
                    <tr>
                      <th>提醒</th>
                      <th>时刻</th>
                      <th>对应策略</th>
                      <th>作用</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.reminders.map((job) => (
                      <tr key={job.id}>
                        <td>
                          <strong>{job.name}</strong>
                          <small>{job.weekdays}</small>
                        </td>
                        <td>{job.times.join(" · ")}</td>
                        <td>{job.related.join("、")}</td>
                        <td>{job.purpose}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>

            <details className="rb-notes">
              <summary>阅读限制</summary>
              <ul>{data.limitations.map((item) => <li key={item}>{item}</li>)}</ul>
            </details>
          </div>

          <aside className="rb-news" aria-label="新闻与宏观背景">
            <h2>新闻与宏观背景</h2>
            <p className="rb-caption">{data.news.note}</p>
            <p className="rb-caption">
              最近刷新 {stamp(data.news.last_refresh_at)} · 库内 {data.news.total} 条
            </p>
            {data.news.empty || !data.news.items.length ? (
              <p className="empty" role="status">{data.news.empty_reason || "暂无新闻或政策条目。"}</p>
            ) : (
              <ul>
                {data.news.items.map((item) => (
                  <li key={item.id}>
                    <div className="rb-news-meta">
                      <span>{MARKET_LABEL[item.market] || item.market}</span>
                      <span>{CATEGORY_LABEL[item.category] || item.category}</span>
                      <span>{stamp(item.published_at || item.fetched_at)}</span>
                    </div>
                    {/^https?:\/\//.test(item.url) ? (
                      <a href={item.url} target="_blank" rel="noreferrer">{item.title}</a>
                    ) : (
                      <strong>{item.title}</strong>
                    )}
                    {item.summary ? <p>{item.summary}</p> : null}
                    <small>{item.source || "本地记录"} · 仅供对照，不驱动策略</small>
                  </li>
                ))}
              </ul>
            )}
          </aside>
        </div>
      )}
    </main>
  );
}
