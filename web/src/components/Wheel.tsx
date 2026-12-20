import names from "../data/hkNames.json";
type Row = {
  stock: string;
  move: number;
  ratio: number;
  trend: boolean;
  side: number;
  turn: number;
  asof: string;
};
type Order = {
  code: string;
  stock: string;
  expiry: string;
  qty: number;
  side: number;
  age: number;
  mark: number;
  buy: number;
  exit: string;
  pnl: number;
  stale: boolean;
};
export type WheelData = {
  error?: string;
  rows: Row[];
  day: string;
  stamp: string;
  final: boolean;
  equity: number;
  orders: Order[];
  holds: Order[];
  trades: Order[];
};
const name = (t: string) => (names as Record<string, string>)[t] ?? t;
const pct = (n: number) => (n * 100).toFixed(2) + "%";
const money = (n: number) => Math.round(n).toLocaleString("zh-HK");
const label = (x: Order) =>
  name(x.stock) + (x.side > 0 ? " 认购 " : " 认沽 ") + x.code;
export function Wheel({ data: d }: { data?: WheelData }) {
  if (!d || d.error)
    return (
      <section role="alert">
        {d?.error ?? "轮证扫描中，等待独立账本更新"}
      </section>
    );
  const aa = d.rows.filter((x) => x.side);
  return (
    <>
      <section className="ha-stats">
        <div>
          轮证模拟资产 · HKD<b>{money(d.equity)}</b>
        </div>
        <div>
          累计收益<b>{pct(d.equity / 1e6 - 1)}</b>
        </div>
        <div>
          持仓<b>{d.holds.length} / 2</b>
        </div>
        <div>
          正股满足 AA
          <b>
            {aa.length} / {d.rows.length}
          </b>
        </div>
        <div>
          下次开盘计划<b>{d.orders.length} 笔</b>
        </div>
      </section>
      <section>
        <h2>
          {d.final ? "收盘确认" : "盘中预览"} · {d.stamp}
        </h2>
        <p>
          {d.orders
            .map(
              (x) => label(x) + " · " + x.expiry + " 到期 · " + x.qty + " 份",
            )
            .join("，") ||
            (aa.length ? "等待合约筛选或没有可用仓位" : "无 AA 信号，暂不开仓")}
        </p>
        {d.holds.map((x) => (
          <p key={x.code}>
            {label(x)}　{x.qty} 份　买入 {x.buy}　估值 {x.mark}{" "}
            {x.stale ? "（无成交，沿用旧价）" : ""}　第 {x.age} 日{" "}
            {x.age >= 3 ? "· 待平仓" : ""}
          </p>
        ))}
        <p>
          独立模拟 · 仅买入认购或认沽证 · 剩余 90–183 天 · 每笔上限 1 万港元 ·
          持有 3 个交易日后于下次开盘退出，零成交顺延。
        </p>
        <details>
          <summary>平仓记录 · {d.trades.length} 笔</summary>
          {d.trades
            .slice()
            .reverse()
            .map((x) => (
              <p key={x.code + x.exit}>
                {x.exit}　{label(x)}　净盈亏 HK$ {money(x.pnl)}
              </p>
            ))}
        </details>
      </section>
      <section>
        <h2>小时波动与方向确认</h2>
        <p>
          近 3 日小时收益折算的 5 日波动 ≥6%，且达到此前 20 日的 1.2
          倍。还需价格偏离后反转、尾段同向及成交达标。AA
          表示条件满足，尚未通过盈利验证。
        </p>
        <div className="ha-list">
          <table>
            <thead>
              <tr>
                {["正股", "小时线起点", "近期波动", "相对波动", "筛选结果"].map(
                  (x) => (
                    <th key={x}>{x}</th>
                  ),
                )}
              </tr>
            </thead>
            <tbody>
              {d.rows.map((x) => (
                <tr key={x.stock}>
                  <td>
                    {name(x.stock)} <small>{x.stock}</small>
                  </td>
                  <td>{x.asof}</td>
                  <td>{pct(x.move)}</td>
                  <td>{x.ratio.toFixed(2)}×</td>
                  <td>
                    {x.side
                      ? x.side > 0
                        ? "AA 认购"
                        : "AA 认沽"
                      : x.move < 0.06
                        ? "波动不足"
                        : x.ratio < 1.2
                          ? "未放大"
                          : !x.turn
                            ? "反转未确认"
                            : "成交或数据不足"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p>
          正股长期趋势观察 ·{" "}
          {d.rows
            .filter((x) => x.trend)
            .map((x) => name(x.stock))
            .join("、") || "无"}
          　价格高于 120 日线且 60 日线高于 20 日前。
        </p>
      </section>
      <section>
        <h2>轮证历史检验 · 2026 年 6 月至 12 月 17 日</h2>
        <p>
          33 个可重叠信号，单边成本假设
          1.5%。按现存合约回看，存在幸存偏差。日线开盘价无法验证盘口成交。
        </p>
        <div className="ha-list">
          <table>
            <thead>
              <tr>
                {["持有期", "单笔均值", "盈利比例", "最差单笔", "组合收益"].map(
                  (x) => (
                    <th key={x}>{x}</th>
                  ),
                )}
              </tr>
            </thead>
            <tbody>
              {[
                ["3 日", "−4.24%", "36.4%", "−42.7%", "−0.065%"],
                ["5 日", "−4.95%", "42.4%", "−52.7%", "−1.23%"],
                ["10 日", "−2.49%", "57.6%", "−78.8%", "−0.16%"],
              ].map((row) => (
                <tr key={row[0]}>
                  {row.map((x) => (
                    <td key={x}>{x}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p>
          组合按整手和两仓上限重放，含现金与未平仓市值。9
          组退出参数均亏损。保守模型选择空仓，模拟账户继续收集 3 日样本。
        </p>
      </section>
    </>
  );
}
