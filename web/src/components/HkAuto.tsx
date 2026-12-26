import { hkScanTime, oldHkScan, usePaperReport } from "./usePaperReport";
import { Wheel, type WheelData } from "./Wheel";
import { HkForward } from "./HkForward";
import { HkStudy } from "./HkStudy";
import { useState } from "react";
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
export type HkSnapshot = {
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
  const [params, setParams] = useState(
    () => new URLSearchParams(location.search),
  );
  const wheel = params.get("view") === "wheel";
  const forward = params.get("view") === "forward";
  const { data, error } = usePaperReport<HkSnapshot>("hk-auto", !forward);
  const [stamp, choose] = useState("");
  const direction = params.get("side");
  const filter =
    direction === (wheel ? "call" : "long")
      ? 1
      : direction === (wheel ? "put" : "short")
        ? -1
        : 0;
  function navigate(to: "stock" | "wheel" | "forward", next = 0) {
    const query = new URLSearchParams();
    if (to !== "stock") query.set("view", to);
    if (next)
      query.set(
        "side",
        to === "wheel" ? (next > 0 ? "call" : "put") : next > 0 ? "long" : "short",
      );
    window.history.replaceState(
      history.state,
      "",
      "/hk-auto" + (query.size ? "?" + query : ""),
    );
    setParams(query);
    if (to !== "stock") choose("");
  }
  const r = data?.report;
  const tabs = (
    <div className="ha-head">
      <button
        aria-pressed={!wheel && !forward}
        onClick={() => navigate("stock", wheel ? 0 : filter)}
      >
        正股 {r ? r.version ?? "V1" : ""}
      </button>
      <button
        aria-pressed={wheel}
        onClick={() => navigate("wheel", wheel ? filter : 0)}
      >
        轮证 AA · 认购 / 认沽
      </button>
      <button aria-pressed={forward} onClick={() => navigate("forward")}>
        前瞻跟踪
      </button>
    </div>
  );
  if (forward)
    return (
      <main className="overview-page ha">
        <small>独立研究　/　香港时间　·　港元</small>
        <h1>港股正股与轮证 <span>仅跟踪</span></h1>
        {tabs}
        <HkForward />
      </main>
    );
  if (!r)
    return (
      <main className="overview-page ha">
        <h1>港股正股与轮证</h1>
        {tabs}
        {error
          ? "读取失败，稍后自动重试"
          : data?.status?.error || "等待首次扫描"}
      </main>
    );
  const v2 = r.version === "V2";
  const view = r.history.find((x) => x.stamp === stamp) ?? r;
  const rows = view.picks.filter((x) => !filter || x.side === filter);
  const filtered = rows.filter((x) => x.action === "市场过滤").length;
  const planned = rows.filter((x) => x.action === "拟开仓");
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
  const active = wheel ? r.wheel : view;
  // hk_auto publishes the wheel independently, even if the stock scan fails.
  const stockError = !wheel && data?.status?.error;
  const old = active?.stamp && oldHkScan(active) && (wheel || view === r);
  return (
    <main className="overview-page ha">
      <small>
        独立模拟账户　/　香港时间　{hkScanTime(active)}　·　
        {wheel ? (r.wheel?.rows?.length ?? "—") : r.total} 只正股　
        {!wheel && r.month && "· 名单 " + r.month}
        {!wheel && "　·　正股调度最近检查 " + (data?.status?.stamp ?? "待确认")}
      </small>
      <h1>
        港股正股与轮证{" "}
        <span>
          {wheel && r.wheel?.error
            ? "更新异常"
            : !active?.stamp
              ? "等待快照"
              : !wheel && view !== r
                ? "历史快照"
                : active.final
                  ? "收盘已确认"
                  : "盘中预览"}
        </span>
      </h1>
      {(error || stockError || old) && (
        <p role="alert">
          仅显示上次快照。
          {error
            ? "工作台连接中断"
            : stockError || "请核对交易日及更新时间。"}
        </p>
      )}
      {tabs}
      {wheel ? (
        <Wheel
          data={r.wheel}
          filter={filter}
          select={(v) => navigate("wheel", v)}
        />
      ) : (
        <>
          <section className="ha-signal">
            <div className="ha-head">
              <h2>
                {filter === 1 ? "做多" : filter === -1 ? "做空" : "多空"}候选 ·{" "}
                {rows.length} 只
              </h2>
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
                  onClick={() => navigate("stock", v)}
                >
                  {["全部", "做多", "做空"][i]}
                </button>
              ))}
            </div>
            <div className="ha-verdict">
              <small>
                {view !== r ? "历史快照 · " : ""}
                {hkScanTime(view)} · {view.final ? "收盘计划" : "盘中预演，未下单"}
              </small>
              <h2>
                {view.regime && view.regime + " · "}
                {planned.length
                  ? "拟开仓 " +
                    planned
                      .map((x) => (x.side > 0 ? "多 " : "空 ") + x.name)
                      .join("、")
                  : filter === 1
                    ? "暂无新增做多计划"
                    : filter === -1
                      ? "暂无新增做空计划"
                      : "暂无新增开仓计划"}
              </h2>
              {filtered > 0 && (
                <p>{filtered} 只候选与市场允许的方向不符，已过滤。</p>
              )}
              {view.regime && (
                <div className="ha-criteria">
                  <div>
                    恒指相对 60 日均线
                    <b>
                      {view.trend == null
                        ? "—"
                        : (view.trend * 100).toFixed(2) + "%"}
                    </b>
                    高于均线才考虑做多，低于才考虑做空
                  </div>
                  <div>
                    站上 20 日均线的成分股占比
                    <b>
                      {view.breadth == null
                        ? "—"
                        : (view.breadth * 100).toFixed(1) + "%"}
                    </b>
                    做多需 ≥ 55%，做空需 ≤ 45%
                  </div>
                </div>
              )}
            </div>
            <p>
              先看计划。收盘确认的拟开仓计划到下一开盘才模拟执行。候补暂未入选，持仓中请核对下方退出预判。
            </p>
            {v2 && (
              <p>
                <b>模型分</b>
                按七项因子和多空方向排序，同次扫描中越高越靠前，不能当胜率。
                <b>偏离度 Z60</b> 表示价格离 60 日均线有几个标准差，−1
                表示低一个标准差。
              </p>
            )}
            {v2 && (
              <details>
                <summary>七项因子、仓位和风险怎么看？</summary>
                <p>
                  模型把中期趋势变化、距昨日高低点中值的距离、Z60、日涨跌、日内价格位置、趋势加速度和相对前
                  20
                  日均价的偏离分别排名，再用训练期权重合成。分数已按多空方向调整，正负号不能用来判断做多或做空。
                </p>
                <p>
                  两项市场条件须同时满足。每仓目标为
                  5%–15%，波动越大仓位越小。ATR 是近 14
                  日的平均真实波幅，止损和止盈分别按 2 倍和 3 倍 ATR
                  设定，触发后等下一开盘模拟。留出期累计亏损
                  7.98%，详见下方策略检验。
                </p>
              </details>
            )}
            <div className="ha-list">
              <table>
                <thead>
                  <tr>
                    {[
                      "计划",
                      "标的",
                      "方向",
                      v2 ? "模型分" : "评级",
                      "快照价 · 港元",
                      "日涨跌",
                      "偏离度 Z60",
                      v2 ? "拐点条件" : "加分理由",
                    ].map((x) => (
                      <th key={x}>{x}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((x) => (
                    <tr key={x.code}>
                      <td>
                        <span
                          className={`status-pill ${x.action === "拟开仓" ? "success" : "neutral"}`}
                        >
                          {x.action}
                        </span>
                      </td>
                      <td>{stock(x)}</td>
                      <td data-label="方向">{side(x)}</td>
                      <td data-label={v2 ? "模型分" : "评级"}>
                        <b>{x.grade}</b>
                      </td>
                      <td data-label="港元">{x.close}</td>
                      <td data-label="日涨跌">
                        {(x.side * x.strength * 100).toFixed(2)}%
                      </td>
                      <td data-label="Z60">{x.z.toFixed(2)}</td>
                      <td data-label={v2 ? "拐点" : "理由"}>
                        {v2
                          ? x.side > 0
                            ? "低位跌势放缓"
                            : "高位涨势放缓"
                          : reasons(x)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {!rows.length && <p>该方向暂无符合条件的标的。</p>}
            </div>
          </section>
          <h2>独立模拟账户 · 最新记录 {r.stamp}</h2>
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
              {!r.holds.length && <p>当前没有正股持仓。</p>}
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
          <HkStudy />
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
