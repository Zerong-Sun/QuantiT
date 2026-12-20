import { Wheel, type WheelData } from "./Wheel";
import { HkStudy } from "./HkStudy";
import { useEffect, useState } from "react";
import "./hkAuto.css";

type Stock = { code: string; name: string; grade: string; side: number };
type Pick = Stock & {
  close: number;
  strength: number;
  z: number;
  setup: boolean;
  trend: boolean;
  breakout: boolean;
  action: string;
};
type Position = Stock & {
  entry: string;
  price: number;
  mark: number;
  age: number;
  reason: string;
  pnl: number;
  exit: string;
  exit_price: number;
};
type Scan = {
  regime?: string;
  trend?: number;
  breadth?: number;
  stamp: string;
  day: string;
  slot: string;
  picks: Pick[];
  final: boolean;
  equity: number;
};
type Report = Scan & {
  wheel?: WheelData;
  version?: string;
  month?: string;
  total: number;
  slots: string[];
  history: Scan[];
  holds: Position[];
  entries: Position[];
  exits: Position[];
  trades: Position[];
  capital: number;
  daily: number;
  net: number;
  nav: { date: string; equity: number }[];
};
type Payload = {
  report: Report | null;
  status: { error: string | null; stamp: string } | null;
};
const money = (n: number) => Math.round(n).toLocaleString("zh-HK");
const pnl = (n: number) => (
  <strong className={n < 0 ? "ha-down" : "ha-up"}>
    {n > 0 ? "+" : ""}
    {money(n)}
  </strong>
);
const side = (p: Stock) => (
  <span className={p.side === 1 ? "ha-up" : "ha-down"}>
    {p.side === 1 ? "做多" : "做空"}
  </span>
);
const stock = (p: Stock) => (
  <>
    <b>{p.name}</b> <small>{p.code}</small>
  </>
);
const reasons = (x: Pick) =>
  [
    x.trend && "中期同向变化",
    x.breakout && (x.side === 1 ? "突破昨高" : "跌破昨低"),
    x.setup && (x.side === 1 ? "超跌修复" : "未深度超跌"),
  ]
    .filter(Boolean)
    .join(" · ") || "基础条件";
export function HkAuto() {
  const [data, set] = useState<Payload>();
  const [error, fail] = useState(false);
  const [wheel, showWheel] = useState(false);
  const [filter, select] = useState(0);
  const [stamp, choose] = useState("");
  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const res = await fetch("/api/v1/hk-auto", { cache: "no-store" });
        if (!res.ok) throw Error();
        const body = await res.json();
        if (active) {
          set(body);
          fail(false);
        }
      } catch {
        if (active) fail(true);
      }
    }
    void load();
    const id = window.setInterval(load, 30000);
    return () => {
      active = false;
      window.clearInterval(id);
    };
  }, []);
  const r = data?.report;
  if (!r)
    return (
      <main className="overview-page">
        <h1>港股多空</h1>
        {error
          ? "读取失败，稍后自动重试"
          : data?.status?.error || "等待首次扫描"}
      </main>
    );
  const v2 = r.version === "V2";
  const view = r.history.find((x) => x.stamp === stamp) ?? r;
  const rows = view.picks.filter((x) => !filter || x.side === filter);
  const planned = view.picks.filter((x) => x.action === "拟开仓");
  const curve = r.nav.map((x) => x.equity);
  const low = Math.min(...curve),
    high = Math.max(...curve);
  const points = curve
    .map((x, i) =>
      [
        (i * 280) / Math.max(1, curve.length - 1),
        46 - (42 * (x - low)) / Math.max(high - low, 1),
      ].join(","),
    )
    .join(" ");
  const active = wheel ? r.wheel : r;
  const old =
    Date.now() -
      Date.parse((active?.stamp ?? r.stamp).replace(" ", "T") + ":00+08:00") >
    75 * 60000;
  return (
    <main className="overview-page ha">
      <small>
        独立模拟账户　/　香港时间　{active?.stamp ?? "待更新"} 更新　·　
        {wheel ? (r.wheel?.rows?.length ?? "—") : r.total}{" "}
        只正股　·　独立调度最近检查 {data?.status?.stamp ?? "待确认"}
      </small>
      <h1>
        港股多空 {wheel ? "轮证" : (r.version ?? "V1")}{" "}
        <span>{active?.final ? "收盘已确认" : "盘中预览"}</span>
      </h1>
      {(error || (!wheel && data?.status?.error) || old) && (
        <p role="alert">
          仅显示上次快照。
          {error
            ? "工作台连接中断"
            : data?.status?.error || "请核对交易日及更新时间。"}
        </p>
      )}
      <div className="ha-head">
        <button aria-pressed={!wheel} onClick={() => showWheel(false)}>
          正股 {r.version ?? "V1"}
        </button>
        <button aria-pressed={wheel} onClick={() => showWheel(true)}>
          轮证 AA
        </button>
      </div>
      {wheel ? (
        <Wheel data={r.wheel} />
      ) : (
        <>
          <section className="ha-stats">
            <div>
              模拟资产 · HKD<b>{money(r.equity)}</b>
            </div>
            <div>
              当日盈亏<b>{pnl(r.daily)}</b>
            </div>
            <div>
              {v2 ? "累计收益 · 前瞻模拟" : "累计收益 · 含回测"}
              <b>{((r.equity / r.capital - 1) * 100).toFixed(2)}%</b>
            </div>
            <div>
              仓位 · 净敞口
              <b>
                {r.holds.length}/5　{((r.net / r.equity) * 100).toFixed(1)}%
              </b>
            </div>
            <div>
              自 {r.nav[0].date} 起
              <svg viewBox="0 0 280 50" aria-label="模拟净值走势" role="img">
                <polyline
                  points={points}
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                />
              </svg>
            </div>
          </section>
          <HkStudy />
          <section>
            <h2>开盘模拟成交 · {r.day}</h2>
            <p>
              {[
                ...r.exits.map(
                  (x) =>
                    "平仓 " +
                    x.name +
                    " " +
                    x.exit_price +
                    "（" +
                    x.reason +
                    "）",
                ),
                ...r.entries.map(
                  (x) =>
                    (x.side > 0 ? "做多 " : "做空 ") + x.name + " " + x.price,
                ),
              ].join("　") || "本次开盘无模拟成交。"}
            </p>
            <small>
              扫描时点　{r.slots.join("　")}
              　·　收盘确认后，下一交易日开盘先平后开。
            </small>
          </section>
          <section>
            {view.regime && (
              <p>
                <b>{view.regime}</b>　恒指相对 60 日均线{" "}
                {((view.trend ?? 0) * 100).toFixed(2)}%　站上 20 日均线的成分股{" "}
                {((view.breadth ?? 0) * 100).toFixed(1)}%　名单 {r.month}
              </p>
            )}
            <div className="ha-head">
              <h2>多空候选 · {view.picks.length} 只</h2>
              <select
                aria-label="查看扫描快照"
                value={stamp}
                onChange={(e) => choose(e.target.value)}
              >
                <option value="">最新扫描</option>
                {r.history.slice(0, -1).map((x) => (
                  <option key={x.stamp} value={x.stamp}>
                    {x.stamp}
                  </option>
                ))}
              </select>
              {[0, 1, -1].map((v, i) => (
                <button
                  key={v}
                  aria-pressed={filter === v}
                  onClick={() => select(v)}
                >
                  {["全部", "做多", "做空"][i]}
                </button>
              ))}
            </div>
            <p>
              {view.stamp}　
              {view.final ? "下次开盘计划" : "按当前价格预演，未下单"}　
              {planned
                .map((x) => (x.side > 0 ? "多 " : "空 ") + x.name)
                .join("、") || "无新增仓位"}
            </p>
            <div className="ha-list">
              <table>
                <thead>
                  <tr>
                    {[
                      v2 ? "模型分" : "评级",
                      "标的",
                      "方向",
                      "现价",
                      "日涨跌",
                      "Z60",
                      v2 ? "拐点条件" : "加分理由",
                      "计划",
                    ].map((x) => (
                      <th key={x}>{x}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((x) => (
                    <tr key={x.code}>
                      <td>
                        <b>{x.grade}</b>
                      </td>
                      <td>{stock(x)}</td>
                      <td>{side(x)}</td>
                      <td>{x.close}</td>
                      <td>{(x.side * x.strength * 100).toFixed(2)}%</td>
                      <td>{x.z.toFixed(2)}</td>
                      <td>
                        {v2
                          ? x.side > 0
                            ? "低位跌势放缓"
                            : "高位涨势放缓"
                          : reasons(x)}
                      </td>
                      <td>{x.action}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {!rows.length && <p>该方向暂无符合条件的标的。</p>}
            </div>
          </section>
          <section>
            <h2>当前持仓 · {r.stamp}</h2>
            <div className="ha-list">
              <table>
                <thead>
                  <tr>
                    {[
                      "标的",
                      "方向",
                      v2 ? "入场分" : "入场评级",
                      "开仓日",
                      "成本",
                      "现价",
                      "持有天数",
                      "净浮盈亏",
                      "退出预判",
                    ].map((x) => (
                      <th key={x}>{x}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {r.holds.map((x) => (
                    <tr key={x.code}>
                      <td>{stock(x)}</td>
                      <td>{side(x)}</td>
                      <td>{x.grade}</td>
                      <td>{x.entry}</td>
                      <td>{x.price}</td>
                      <td>{x.mark}</td>
                      <td>{x.age}</td>
                      <td>{pnl(x.pnl)}</td>
                      <td>{x.reason || "持有"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <section>
            <details>
              <summary>近期平仓记录</summary>
              <div className="ha-list">
                <table>
                  <thead>
                    <tr>
                      {[
                        "标的",
                        "方向",
                        "入场日",
                        "平仓日",
                        "开仓价",
                        "平仓价",
                        "原因",
                        "净收益",
                      ].map((x) => (
                        <th key={x}>{x}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {r.trades.map((x) => (
                      <tr key={x.code + x.exit}>
                        <td>{stock(x)}</td>
                        <td>{side(x)}</td>
                        <td>{x.entry}</td>
                        <td>{x.exit}</td>
                        <td>{x.price}</td>
                        <td>{x.exit_price}</td>
                        <td>{x.reason}</td>
                        <td>{pnl(x.pnl)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          </section>
          <small>
            {v2 ? (
              "V2 左侧拐点 · 按训练期因子得分排序。恒指高于 60 日线且广度 ≥55% 只做多，低于 60 日线且广度 ≤45% 只做空，其余空仓。每仓 5%–15%，止损 2 ATR、止盈 3 ATR，趋势退出或最多持有 10 日。单边成本 0.25%，借券年费 3%。2026-12-17 起独立模拟，未连接券商，未验证可借量。"
            ) : (
              <>
                AA → A+ → A → B+ 按条件数排序，评级不代表胜率。每仓
                20%，收盘检查止盈 6%、止损 4%、斜率反向及持有满 5 日。单边成本
                0.25%，借券年费
                3%。独立调度，未连接券商，未验证实际可借券量。2026-12-17
                起跟踪，之前为回测。
              </>
            )}
          </small>
        </>
      )}
    </main>
  );
}
