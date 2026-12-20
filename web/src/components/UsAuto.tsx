import { UsValue, type ValueScan } from "./UsValue";
import { useEffect, useState } from "react";
import study from "../data/usStudy.json";
import "./hkAuto.css";
type Stock = { code: string; side: number; price: number };
type Pick = Stock & { change: number; score: number; action: string };
type Hold = Stock & {
  mark: number;
  entry: string;
  age: number;
  pnl: number;
  reason: string;
  take: number;
  stop: number;
};
type Scan = {
  slot: string;
  day: string;
  final: boolean;
  picks: Pick[];
  reg: number;
  streak: number;
  distance: number;
  momentum: number;
  breadth: number;
  spy: number;
};
type Report = Scan & {
  value?: ValueScan;
  stamp: string;
  history: Scan[];
  slots: string[];
  nextDay: string;
  total: number;
  equity: number;
  daily: number;
  gross: number;
  holds: Hold[];
  trades: (Hold & { fill: number; exit: string })[];
};
type Body = {
  report: Report | null;
  status: { error: string | null; stamp: string } | null;
};
const pct = (n: number) => (100 * n).toFixed(2) + "%";
const usd = (n: number) =>
  n.toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 2,
  });
const side = (s: number) => (s > 0 ? "做多" : "做空");
const names: Record<string, string> = {
  combined: "美股多空",
  long: "仅做多",
  short: "仅做空",
  stress: "成本压力",
  baseline: "拐点基线",
  selected: "首轮优选",
};
function Research() {
  const [windowKey, change] = useState("test");
  const rows = study.rows.filter((r) => r.period === windowKey);
  const lo = Math.min(...study.nav),
    hi = Math.max(...study.nav);
  const points = study.nav
    .map((v, i) =>
      [
        (i * 960) / (study.nav.length - 1),
        99 - ((v - lo) * 96) / (hi - lo),
      ].join(","),
    )
    .join(" ");
  return (
    <section>
      <details>
        <summary>
          历史回测 · 多空 +4.29%　最大回撤 2.53%　仅做空 −1.88%　逐年重选 −7.72%
        </summary>
        <p>
          2025 年至 2026-12-16 · 100 万美元组合净值 ·
          复查期已用于研究，前瞻模拟单独记账。
        </p>
        <svg
          role="img"
          aria-label="美股多空复查净值"
          width="100%"
          height="102"
          viewBox="0 0 960 102"
          preserveAspectRatio="none"
        >
          <path
            d={"M0 " + (99 - ((1e6 - lo) * 96) / (hi - lo)) + " h960"}
            stroke="currentColor"
            opacity=".25"
            strokeDasharray="6 4"
          />
          <polyline
            points={points}
            stroke="var(--moss)"
            strokeWidth="2"
            vectorEffect="non-scaling-stroke"
            fill="none"
          />
        </svg>
        <div className="ha-head">
          {[
            ["train", "训练期 2017–22"],
            ["validation", "验证期 2023–24"],
            ["test", "复查 2025–26"],
            ["2025", "2025"],
            ["2026", "2026"],
          ].map(([id, title]) => (
            <button
              key={id}
              aria-pressed={windowKey === id}
              onClick={() => change(id)}
            >
              {title}
            </button>
          ))}
        </div>
        <div className="ha-list">
          <table>
            <thead>
              <tr>
                {[
                  "策略",
                  "累计净收益",
                  "最大回撤",
                  "平均总仓位",
                  "多 / 空平仓",
                  "空仓天数占比",
                ].map((x) => (
                  <th key={x}>{x}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {[...rows, ...(windowKey === "test" ? study.first : [])].map(
                (r) => (
                  <tr key={r.variant}>
                    <td>{names[r.variant]}</td>
                    <td>{r.net.toFixed(2)}%</td>
                    <td>{r.dd.toFixed(2)}%</td>
                    <td>{r.gross.toFixed(2)}%</td>
                    <td>
                      {r.longs} / {r.shorts}
                    </td>
                    <td>{r.flat.toFixed(1)}%</td>
                  </tr>
                ),
              )}
            </tbody>
          </table>
        </div>
        <p>
          本段 SPY 持有回报 {rows[0].spy.toFixed(2)}
          %。各段独立起算。压力测试按单边 0.25% 和年化借券
          6%。当前股票池回看存在幸存偏差，未验证可借量。
        </p>
        <h2>逐年重选参数 · 2021–2026</h2>
        <p>
          每年只用此前数据选型，逐年重置并复合收益。6 年中有 4
          年亏损，参数稳定性不足。此实验与上方固定规则的区间和方法不同。
        </p>
        <div className="ha-list">
          <table>
            <thead>
              <tr>
                <th>年份</th>
                <th>确认期</th>
                <th>持有上限</th>
                <th>净收益</th>
                <th>最大回撤</th>
              </tr>
            </thead>
            <tbody>
              {study.walk.map((w) => (
                <tr key={w.year}>
                  <td>{w.year}</td>
                  <td>{w.mode.slice(-1)} 日</td>
                  <td>{w.hold} 日</td>
                  <td>{w.net.toFixed(2)}%</td>
                  <td>{w.dd.toFixed(2)}%</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  );
}
export function UsAuto() {
  const [data, set] = useState<Body>();
  const [error, fail] = useState(false);
  const [filter, select] = useState(0);
  const [slot, choose] = useState("");
  useEffect(() => {
    let live = true;
    async function load() {
      try {
        const res = await fetch("/api/v1/us-auto", { cache: "no-store" });
        if (!res.ok) throw Error();
        const body = await res.json();
        if (live) {
          set(body);
          fail(false);
        }
      } catch {
        if (live) fail(true);
      }
    }
    void load();
    const timer = setInterval(load, 30000);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, []);
  const r = data?.report;
  if (!r)
    return (
      <main className="overview-page ha">
        <h1>美股多空</h1>
        {error ? "工作台连接失败" : (data?.status?.error ?? "等待首次扫描")}
      </main>
    );
  const view = r.history.find((x) => x.day + x.slot === slot) ?? r;
  const picks = view.picks.filter((x) => !filter || x.side === filter);
  const plan = view.picks.filter((x) => x.action === "拟开仓");
  const stale =
    data?.status && Date.now() - Date.parse(data.status.stamp) > 12 * 60000;
  return (
    <main className="overview-page ha">
      <small>
        纽约时间 · 扩展扫描 {r.value?.rows.length ?? "—"} 只 · 模拟账户{" "}
        {r.total} 只　调度检查{" "}
        {data?.status?.stamp.slice(0, 16).replace("T", " ")}
      </small>
      <h1>
        美股多空 <span>{r.final ? "收盘已确认" : "盘中预览"}</span>
      </h1>
      {(stale || error || data?.status?.error) && (
        <p role="alert">
          仅显示上次快照。
          {error ? "连接失败" : data?.status?.error || "调度未更新"}
        </p>
      )}
      <UsValue scan={r.value} />
      <h2>原策略模拟账户 · {r.total} 只正股</h2>
      <section className="ha-stats">
        <div>
          模拟资产 · USD<b>{usd(r.equity)}</b>
        </div>
        <div>
          当日盈亏<b>{usd(r.daily)}</b>
        </div>
        <div>
          前瞻收益<b>{pct(r.equity / 1e6 - 1)}</b>
        </div>
        <div>
          总仓位<b>{pct(r.gross)}</b>
        </div>
        <div>
          持仓数量<b>{r.holds.length} / 3</b>
        </div>
      </section>
      <section>
        <div className="ha-head">
          <h2>
            {view.reg === 1 ? "偏多" : view.reg === -1 ? "偏空" : "震荡"} · 连续{" "}
            {view.streak} 日
          </h2>
          <select
            aria-label="美股扫描快照"
            value={slot}
            onChange={(e) => choose(e.target.value)}
          >
            <option value="">最新扫描</option>
            {r.history.slice(0, -1).map((x) => (
              <option key={x.slot} value={x.day + x.slot}>
                {x.slot}
              </option>
            ))}
          </select>
        </div>
        <p>
          {view.day} {view.slot}　SPY {usd(view.spy)}　相对 60 日线{" "}
          {pct(view.distance)}　20 日涨跌 {pct(view.momentum)}　站上 20 日线{" "}
          {pct(view.breadth)}
        </p>
        <h2>
          {view.final ? r.nextDay + " 开盘计划" : "按当前价格预演"} ·{" "}
          {plan.map((x) => side(x.side) + " " + x.code).join("、") ||
            "暂无新增仓位"}
        </h2>
        <p>
          {!view.reg
            ? "广度与指数未共同确认，暂停开仓。"
            : view.streak < 6
              ? "等待连续 6 个交易日同向确认。"
              : view.reg * view.momentum <= 0
                ? "等待 SPY 20 日涨跌与方向一致。"
                : "市场条件通过，按强度排序。"}
        </p>
        <div className="ha-head">
          <h2>候选 · {picks.length} 只</h2>
          {[0, 1, -1].map((s) => (
            <button
              key={s}
              aria-pressed={filter === s}
              onClick={() => select(s)}
            >
              {s ? side(s) : "全部"}
            </button>
          ))}
        </div>
        <div className="ha-list">
          <table>
            <thead>
              <tr>
                {["代码", "方向", "价格", "日涨跌", "趋势得分", "计划"].map(
                  (k) => (
                    <th key={k}>{k}</th>
                  ),
                )}
              </tr>
            </thead>
            <tbody>
              {picks.map((x) => (
                <tr key={x.code}>
                  <td>
                    <b>{x.code}</b>
                  </td>
                  <td>{side(x.side)}</td>
                  <td>{usd(x.price)}</td>
                  <td>{pct(x.change)}</td>
                  <td>{x.score.toFixed(2)}</td>
                  <td>{x.action}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {!picks.length && <p>该方向没有符合条件的候选。</p>}
        <small>
          纽约扫描时点　{r.slots.join("　")}
          　收盘确认后，下一交易日开盘先平后开。
        </small>
      </section>
      <section>
        <h2>当前持仓 · {r.day}</h2>
        {!r.holds.length && <p>空仓，等待信号。</p>}
        {r.holds.map((x) => (
          <p key={x.code}>
            <b>
              {x.code} · {side(x.side)}
            </b>
            　{x.entry} 开仓 {usd(x.price)}　现价 {usd(x.mark)}　{usd(x.pnl)}
            　止损 {usd(x.stop)}　止盈 {usd(x.take)}　第 {x.age} 日 · {x.reason}
          </p>
        ))}
        <details>
          <summary>最近平仓记录 · {r.trades.length}</summary>
          {r.trades.map((x) => (
            <p key={x.code + x.exit}>
              {x.code} {side(x.side)}　{x.entry} → {x.exit}　{usd(x.price)} →{" "}
              {usd(x.fill)}　{usd(x.pnl)}　{x.reason}
            </p>
          ))}
        </details>
      </section>
      <Research />
      <small>
        SPY 高于 60 日线且广度 ≥55% 时偏多，低于 60 日线且广度 ≤45% 时偏空。连续
        6 日同向且 20 日动量确认后允许开仓，按中期涨跌幅与波动率之比排序。每仓
        5%，止损 2 ATR、止盈 3 ATR，最长 10 个交易日。单边成本
        0.10%，假设借券年费 3%。2026-12-17 起模拟，未连接券商。
      </small>
    </main>
  );
}
