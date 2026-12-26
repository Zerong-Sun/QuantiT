import names from "../data/hkNames.json";
import { hkScanTime } from "./usePaperReport";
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
  price?: number;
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
function result(row: Row) {
  if (row.side) return row.side > 0 ? "AA 认购" : "AA 认沽";
  if (row.move < 0.06) return "波动不足";
  if (row.ratio < 1.2) return "未放大";
  return row.turn ? "成交或数据未达标" : "反转未确认";
}

export function Wheel({
  data: d,
  filter,
  select,
}: {
  data?: WheelData;
  filter: number;
  select: (side: number) => void;
}) {
  if (!d || d.error)
    return (
      <section role="alert">
        {d?.error ?? "轮证扫描中，等待独立账本更新"}
      </section>
    );
  const aa = d.rows.filter((x) => x.side);
  const rows = filter ? aa.filter((x) => x.side === filter) : d.rows;
  const orders = d.orders.filter((x) => !filter || x.side === filter);
  const direction = filter === 1 ? "认购" : filter === -1 ? "认沽" : "全部";
  const count = filter ? rows.length : aa.length;
  return (
    <>
      <section className="ha-signal">
        <div className="ha-head">
          <h2>小时波动与方向确认</h2>
          {[0, 1, -1].map((side, i) => (
            <button
              key={side}
              aria-pressed={filter === side}
              onClick={() => select(side)}
            >
              {["全部正股", "仅认购", "仅认沽"][i]}
            </button>
          ))}
        </div>
        <div className="ha-verdict">
          <small>
            {hkScanTime(d)} · {d.final ? "收盘确认" : "盘中预演，未下单"}
          </small>
          <h2>
            {direction} · {count} 只正股达到 AA ·{" "}
            {d.final ? orders.length + " 笔合约计划" : "收盘后筛合约"}
          </h2>
          {!count && (
            <p>
              暂无{filter ? direction : ""}信号。查看全部正股可核对未达标原因。
            </p>
          )}
          {!!count && d.final && !orders.length && (
            <p>
              正股已达标，未生成该方向的合约计划。仍需通过期限、流动性、整手预算和仓位检查。
            </p>
          )}
          {d.final &&
            orders.map((x) => (
              <p key={x.code}>
                <b>{label(x)}</b> · {x.expiry} 到期 · {money(x.qty)} 份
                {x.price != null && " · 筛选价 HK$ " + x.price.toFixed(3)} ·
                下一开盘模拟，可能跳过
              </p>
            ))}
          <div className="ha-criteria">
            <div>
              正股波动与反转<b>≥ 6%　且 ≥ 1.2 倍</b>近 3 日小时收益折算成 5
              日波动，与此前 20 日比较。向上反转看认购，向下看认沽。
            </div>
            <div>
              合约距下一开盘的剩余期限<b>90–183 天</b>每笔按含费 9,000
              港元取整手，下一开盘含费超 1 万港元则跳过。
            </div>
          </div>
        </div>
        <p>
          <b>AA 只表示正股通过筛选。</b>还要看合约代码和计划。9
          组历史实验均亏损，模拟未验证实际盘口成交。
        </p>
        {!!rows.length && (
          <div className="ha-list">
            <table>
              <thead>
                <tr>
                  {[
                    "筛选结果",
                    "正股",
                    "5 日波动 ≥ 6%",
                    "相对波动 ≥ 1.2 倍",
                    "反转方向",
                    "小时线起点",
                  ].map((x) => (
                    <th key={x}>{x}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((x) => (
                  <tr key={x.stock}>
                    <td>
                      <span
                        className={`status-pill ${x.side ? "success" : "neutral"}`}
                      >
                        {result(x)}
                      </span>
                    </td>
                    <td>
                      <b>{name(x.stock)}</b> <small>{x.stock}</small>
                    </td>
                    <td data-label="5 日波动">
                      {pct(x.move)} {x.move >= 0.06 ? "达标" : "不足"}
                    </td>
                    <td data-label="相对波动">
                      {x.ratio.toFixed(2)}× {x.ratio >= 1.2 ? "达标" : "不足"}
                    </td>
                    <td data-label="反转">
                      {x.turn > 0 ? "向上" : x.turn < 0 ? "向下" : "未确认"}
                    </td>
                    <td data-label="小时起点">{x.asof}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {!rows.length && (
          <button onClick={() => select(0)}>
            查看 {d.rows.length} 只正股的筛选结果
          </button>
        )}
        <details>
          <summary>反转和成交条件怎么看？</summary>
          <p>
            认购要求昨日价格低于或等于 60
            日均线减一个标准差，今日回升、尾段走高且处于当日区间上方
            40%。认沽方向相反。还需至少 5 条小时数据、估算成交额达到 1
            亿港元并通过异常波动检查。表中显示首个未通过的条件。
          </p>
          <p>
            正股长期趋势观察 ·{" "}
            {d.rows
              .filter((x) => x.trend)
              .map((x) => name(x.stock))
              .join("、") || "无"}
            　价格高于 120 日线且 60 日线高于 20 日前。
          </p>
        </details>
      </section>
      <h2>三日持有模拟 · 全部方向</h2>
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
          全部合约计划<b>{d.final ? d.orders.length + " 笔" : "待收盘"}</b>
        </div>
      </section>
      <section>
        <h2>轮证持仓 · {d.holds.length} 笔</h2>
        {d.holds.map((x) => (
          <p key={x.code}>
            {label(x)}　{x.qty} 份　买入 {x.buy}　估值 {x.mark}{" "}
            {x.stale ? "（无成交，沿用旧价）" : ""}　第 {x.age} 日{" "}
            {x.age >= 3 ? "· 待平仓" : ""}
          </p>
        ))}
        <p>
          一日持有对照另行记账，本页只展示三日主模拟。最多两仓 · 单边成本假设
          1.5% · 持有 3 个交易日后于下次开盘退出，零成交顺延。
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
