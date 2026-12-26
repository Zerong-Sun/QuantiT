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
  exit_policy?: string;
  deadline?: string;
};
type Holding = Order & {
  entry: string;
  age: number;
  mark: number;
  buy: number;
  stale: boolean;
  peak?: number | null;
  exit_reason?: "stop" | "trail" | "limit";
  exit_signal?: string;
  exit_delay?: number;
  reconstructed?: boolean;
};
type Trade = Holding & {
  exit: string;
  sell: number;
  pnl: number;
};
export type WheelData = {
  error?: string;
  rows: Row[];
  day: string;
  stamp: string;
  final: boolean;
  call_missed?: boolean;
  equity: number;
  orders: Order[];
  holds: Holding[];
  trades: Trade[];
};
const name = (t: string) => (names as Record<string, string>)[t] ?? t;
const pct = (n: number) => (n * 100).toFixed(2) + "%";
const money = (n: number) => Math.round(n).toLocaleString("zh-HK");
const label = (x: Order) =>
  name(x.stock) + (x.side > 0 ? " 认购 " : " 认沽 ") + x.code;
const reasons = { stop: "触发止损", trail: "触发回撤止盈", limit: "达到时间上限" };
// A historical order keeps the exit policy it was issued with.
const flexible = (x: Order) => x.side === 1 && x.exit_policy === "call_flex10";
const policy = (x: Order) => flexible(x) ? "10 日灵活退出" : "固定持有 3 日";

function exitStatus(x: Holding, d: WheelData) {
  if (!flexible(x)) return x.age >= 3 ? "待平仓" : "持有中";
  if (!d.final && x.exit_reason) return "退出指令已锁定，今日成交待确认";
  if (x.exit_reason)
    return x.exit_delay || (x.exit_signal && x.exit_signal < d.day)
      ? "退出顺延，指令保留"
      : "待下一开盘卖出";
  if (!d.final) return "等待收盘判断";
  return x.stale ? "持有中，暂无有效收盘价" : "持有中，收盘未触发退出";
}

function ExitDetails({ item }: { item: Holding }) {
  if (!flexible(item)) return <>{policy(item)}</>;
  return (
    <>
      {policy(item)} · 跟踪峰值（含买价）{item.peak ?? "—"} · T+10 开盘 {item.deadline ?? "—"}
      {item.exit_reason && <> · {item.exit_signal} {reasons[item.exit_reason]}</>}
      {!!item.exit_delay && <> · 已顺延 {item.exit_delay} 个交易日</>}
      {item.reconstructed && " · 含漏日回放"}
    </>
  );
}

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
  const missedCall = d.call_missed && filter !== -1;
  const previewTrades = !d.final && d.trades.some(x => x.exit === d.day);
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
          {missedCall && <p role="alert">已错过认购登记窗口，未追开。</p>}
          {!missedCall && !!count && d.final && !orders.length && (
            <p>
              正股已达标，未生成该方向的合约计划。仍需通过期限、流动性、整手预算和仓位检查。
            </p>
          )}
          {d.final &&
            orders.map((x) => (
              <p key={x.code}>
                <b>{label(x)}</b> · {x.expiry} 到期 · {money(x.qty)} 份
                {x.price != null && " · 筛选价 HK$ " + x.price.toFixed(3)} ·{" "}
                {policy(x)}{flexible(x) && x.deadline && " · T+10 开盘 " + x.deadline}
                {" "}· 下一开盘模拟，可能跳过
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
          {filter !== -1 && (
            <div role="group" aria-label="认购退出规则">
              <div className="ha-criteria">
                <div>
                  2026-12-28 起的新认购信号<b>T+1 至 T+10 开盘尝试退出</b>
                  买入开盘记为 T。从当天收盘起，每个交易日按有效收盘价判断，
                  触发后下一开盘卖出。最晚在 T+9 收盘锁定指令，T+10 开盘尝试退出。
                </div>
                <div>
                  探索性阈值<b>止损 15% · 回撤止盈 10%</b>
                  轮证收盘价较买价下跌至少 15% 时止损。收盘峰值较买价上涨至少
                  25% 后，从峰值回落至少 10% 时止盈。
                </div>
              </div>
              <p>
                原 24 股 AA 回放（2026 年 6/1–12/17，单边成本 1.5%）中，灵活退出的认购证平仓 10 笔，
                平均持有 5.3 个交易日，合计净亏 4,604 港元。结果仅供探索。
              </p>
            </div>
          )}
          <p>
            认沽和旧认购仍固定持有 3 个交易日，下一开盘卖出。
            停牌、无成交或缺少有效开盘价时保留指令，实际卖出可能晚于计划。
          </p>
        </div>
        <p>
          <b>AA 只表示正股通过筛选。</b>还要看合约代码和计划。旧版 9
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
      <h2>轮证 AA 主模拟 · 全部方向</h2>
      {!d.final && <p>盘中预演 · 当日资产、持仓与成交待收盘确认，顺延天数只计已收盘的交易日。</p>}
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
      <section aria-label="轮证持仓与平仓">
        <h2>轮证持仓 · {d.holds.length} 笔</h2>
        {d.holds.map((x) => (
          <p key={x.code}>
            <b>{label(x)} · {exitStatus(x, d)}</b>
            <br />
            {x.entry} 买入 · 第 {x.age} 日 · {money(x.qty)} 份 · 买价 {x.buy} · 估值 {x.mark}
            {x.stale && "（无有效成交价，沿用旧价）"}
            <br />
            <ExitDetails item={x} />
          </p>
        ))}
        <p>
          买入日为第 1 日。最多两仓，单边成本假设 1.5%。一日持有对照另行记账。
        </p>
        <details>
          <summary>平仓记录 · {d.trades.length} 笔{previewTrades && "（含盘中预演）"}</summary>
          {d.trades
            .slice()
            .reverse()
            .map((x) => (
              <p key={x.code + x.exit}>
                <b>{label(x)} · {!d.final && x.exit === d.day && "盘中预演 · "}净盈亏 HK$ {money(x.pnl)}</b>
                <br />
                {x.entry} 买入 {x.buy} · {x.exit} 卖出 {x.sell} · <ExitDetails item={x} />
              </p>
            ))}
        </details>
      </section>
      <section>
        <h2>固定持有期历史对照 · 2026 年 6 月至 12 月 17 日</h2>
        <p>
          下表包含固定持有 10 日的结果，未检验新认购的灵活退出规则。
          每档的单笔指标来自 33 个可重叠信号，组合按实际模拟平仓笔数另列。单边成本假设
          1.5%。按现存合约回看，存在幸存偏差。日线开盘价无法验证盘口成交。
        </p>
        <div className="ha-list">
          <table>
            <thead>
              <tr>
                {["持有期", "单笔均值", "盈利比例", "最差单笔", "组合已平 / 未平", "组合收益"].map(
                  (x) => (
                    <th key={x}>{x}</th>
                  ),
                )}
              </tr>
            </thead>
            <tbody>
              {[
                ["3 日", "−4.24%", "36.4%", "−42.7%", "13 / 1", "−0.065%"],
                ["5 日", "−4.95%", "42.4%", "−52.7%", "11 / 1", "−1.23%"],
                ["10 日", "−2.49%", "57.6%", "−78.8%", "9 / 1", "−0.16%"],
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
          组合含认购与认沽，按整手和两仓上限重放。此表未预扣期末未平仓退出费，灵活退出回放已预扣。9
          组旧版退出参数均亏损。保守模型选择空仓。
        </p>
      </section>
    </>
  );
}
