import { useState } from "react";
type Item = {
  code: string;
  name: string;
  size: string;
  value: boolean;
  extra?: boolean;
  price?: number;
  change?: number;
  pe?: number;
  pb?: number;
  div?: number;
  ma20?: number;
  ma60?: number;
  score?: number;
  status: string;
  focus: boolean;
  cheap?: boolean;
  side: number;
  time?: string;
};
export type ValueScan = {
  day: string;
  stamp: string;
  asof: string;
  valid: number;
  warning?: string;
  rows: Item[];
};
const fmt = (n?: number, end = "") => (n == null ? "—" : n.toFixed(2) + end);
const groups: [string, (r: Item) => boolean][] = [
  ["价值回稳", (r) => r.focus],
  ["大盘价值", (r) => r.size === "spy" && r.value],
  ["中盘价值", (r) => r.size === "mdy" && r.value],
  ["标普 500", (r) => r.size === "spy" && !r.extra],
  ["中盘池", (r) => r.size === "mdy"],
  ["全部股票", () => true],
];
export function UsValue({ scan: v }: { scan?: ValueScan }) {
  const [group, choose] = useState(0);
  const [query, search] = useState("");
  const [mode, filter] = useState("");
  const [limit, more] = useState(20);
  if (!v) return <section>价值股扫描更新中</section>;
  const selected = v.rows
    .filter(groups[group][1])
    .filter(
      (r) =>
        (r.code + " " + r.name)
          .toLowerCase()
          .includes(query.trim().toLowerCase()) &&
        (!mode ||
          (mode === "cheap"
            ? r.cheap
            : mode === "long"
              ? r.side === 1
              : r.side === -1)),
    );
  return (
    <section aria-label="美股价值扫描">
      <div className="ha-head">
        <h2>价值股扫描 · {v.rows.length} 只</h2>
        <small>
          纽约 {v.stamp.slice(0, 16).replace("T", " ")}　有效日线 {v.valid} /{" "}
          {v.rows.length}
        </small>
      </div>
      {v.warning && <p role="alert">{v.warning}</p>}
      <div className="ha-head">
        {groups.map(([name, test], i) => (
          <button
            key={name}
            aria-pressed={i === group}
            onClick={() => {
              choose(i);
              filter("");
              search("");
              more(20);
            }}
          >
            {name} {v.rows.filter(test).length}
          </button>
        ))}
      </div>
      <div className="ha-head">
        <input
          aria-label="搜索价值股"
          placeholder="代码或英文公司名"
          value={query}
          onChange={(e) => {
            search(e.target.value);
            choose(5);
            filter("");
            more(20);
          }}
        />
        <select
          aria-label="估值与趋势筛选"
          value={mode}
          onChange={(e) => {
            filter(e.target.value);
            more(20);
          }}
        >
          <option value="">全部条件</option>
          <option value="cheap">估值达标</option>
          <option value="long">多头形态</option>
          <option value="short">空头形态</option>
        </select>
        <small>匹配 {selected.length} 只 · 仅观察，不执行模拟订单</small>
      </div>
      <div style={{ overflowX: "auto", maxHeight: 435 }}>
        <table>
          <thead>
            <tr>
              {[
                "股票",
                "分组",
                "美元",
                "涨跌",
                "市盈率",
                "市净率",
                "股息率",
                "20 日线",
                "60 日线",
                "筛选结果",
                "趋势形态",
                "纽约报价",
              ].map((t) => (
                <th key={t}>{t}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {selected.slice(0, limit).map((r) => (
              <tr key={r.code}>
                <td title={r.name}>
                  <b>{r.code}</b>
                  <small
                    style={{
                      display: "block",
                      maxWidth: 155,
                      overflow: "hidden",
                      whiteSpace: "nowrap",
                      textOverflow: "ellipsis",
                    }}
                  >
                    {r.name}
                  </small>
                </td>
                <td>
                  {r.size === "spy" ? "大盘" : "中盘"}
                  {r.value ? "价值" : ""}
                </td>
                <td>{fmt(r.price)}</td>
                <td className={(r.change ?? 0) < 0 ? "ha-down" : "ha-up"}>
                  {fmt(r.change, "%")}
                </td>
                <td>{fmt(r.pe)}</td>
                <td>{fmt(r.pb)}</td>
                <td>{fmt(r.div, "%")}</td>
                <td>{fmt(r.ma20)}</td>
                <td>{fmt(r.ma60)}</td>
                <td>{r.status}</td>
                <td>{r.side === 1 ? "多头" : r.side === -1 ? "空头" : "—"}</td>
                <td>{r.time ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {!selected.length && <p>暂无符合当前条件的股票。</p>}
      {selected.length > limit && (
        <button onClick={() => more(limit + 50)}>显示更多</button>
      )}
      <details>
        <summary>价值回稳的筛选依据</summary>
        <p>
          按 {v.asof} 的 SPY、MDY 及 SPYV、MDYV
          基金持仓划分大盘、中盘和价值风格。价值基金成分中，市盈率 4–18
          倍、市净率为正且不超过 3 倍才算估值达标。价格至少 5 美元，20
          日成交额中位数至少 2,000 万美元。
        </p>
        <p>
          回稳要求价格高于 60 日线、距 20 日线不超过
          3%，当天上涨且位于日内区间上方
          40%。按低市盈率、低市净率和股息率综合排序。趋势形态独立判断，不含整个市场的开仓过滤。基金持仓是指数代理，数据不足或异常时不列入回稳名单。
        </p>
      </details>
    </section>
  );
}
