import { useState } from "react";
import study from "../data/hkV2.json";

const windows = [
  ["train", "训练 · 2021.04–2023"],
  ["validation", "验证 · 2024"],
  ["test", "留出 · 2025–2026.09"],
  ["recent", "复查 · 2026.10–12.16"],
];
const series = [
  ["V1", "#aa4936"],
  ["V2", "#14745a"],
  ["HSI", "#52699c"],
] as const;
const pct = (v: number) => v.toFixed(2) + "%";
export function HkStudy() {
  const [windowKey, change] = useState("test");
  const [cost, select] = useState(2);
  const rows = study.periods.filter((x) => x.period === windowKey);
  const v = study.periods.find((x) => x.period === "test" && x.index === "V2")!;
  const vals = [...Object.values(study.curves).flat(), 1e6];
  const low = Math.floor(Math.min(...vals) / 1e5) * 10 - 100;
  const high = Math.ceil(Math.max(...vals) / 1e5) * 10 - 100;
  const y = (r: number) => 14 + ((high - r) * 180) / (high - low);
  return (
    <section>
      <details>
        <summary>
          策略检验 · V2 留出期 {pct(v.net)}，最大回撤 {pct(-v.dd)}
          　｜　历史回测
        </summary>
        <p style={{ marginTop: 12 }}>
          固定上月末恒指名单，每月更新。分段重置 100
          万港元，正股多空模拟。指数为价格对照。前瞻模拟单独记账。
        </p>
        <div className="ha-head">
          {windows.map(([id, label]) => (
            <button
              key={id}
              aria-pressed={id === windowKey}
              onClick={() => change(id)}
            >
              {label}
            </button>
          ))}
        </div>
        <div style={{ overflowX: "auto" }}>
          <table>
            <thead>
              <tr>
                {[
                  "版本",
                  "净收益",
                  "最大回撤",
                  "平均总仓位",
                  "空仓日",
                  "平仓笔数",
                  "恒指",
                ].map((x) => (
                  <th key={x}>{x}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.index}>
                  <td>{r.index}</td>
                  <td>{pct(r.net)}</td>
                  <td>{pct(-r.dd)}</td>
                  <td>{pct(r.gross)}</td>
                  <td>{pct(r.flat)}</td>
                  <td>{r.closed}</td>
                  <td>{pct(r.HSI)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {windowKey === "test" && (
          <>
            <h3 style={{ marginTop: 18 }}>累计收益 · 430 个交易日</h3>
            {series.map(([k, color]) => (
              <b key={k} style={{ color, marginRight: 20 }}>
                {k === "HSI" ? "恒指" : k}{" "}
                {pct(study.curves[k].slice(-1)[0] / 10000 - 100)}
              </b>
            ))}
            <svg
              viewBox="0 0 760 220"
              style={{ display: "block", width: "100%", maxHeight: 325 }}
              role="img"
              aria-label="留出期累计收益，恒指上涨，V1 和 V2 亏损"
            >
              {[high, 0, -30, low].map((v) => (
                <g key={v}>
                  <text x="0" y={y(v) + 4} fill="#60716c" fontSize="12">
                    {v}%
                  </text>
                  <path
                    stroke={v ? "#e3ebe6" : "#adbbb2"}
                    d={`M42 ${y(v)}H755`}
                  />
                </g>
              ))}
              {series.map(([k, color]) => (
                <polyline
                  key={k}
                  stroke={color}
                  strokeWidth="2"
                  fill="none"
                  points={[1e6, ...study.curves[k]]
                    .map((n, i) =>
                      [
                        42 + (713 * i) / study.curves[k].length,
                        y(n / 10000 - 100),
                      ].join(","),
                    )
                    .join(" ")}
                />
              ))}
              <g fontSize="12" fill="#60716c">
                <text x="42" y="214">
                  2025.01
                </text>
                <text x="755" textAnchor="end" y="214">
                  2026.09
                </text>
              </g>
            </svg>
            <label>
              V2 单边成本 / 年借券费　
              <select value={cost} onChange={(e) => select(+e.target.value)}>
                {[
                  "0 / 0",
                  "0.10% / 3%",
                  "0.25% / 3%",
                  "0.50% / 6%",
                  "0.75% / 10%",
                ].map((v, i) => (
                  <option key={v} value={i}>
                    {v}
                  </option>
                ))}
              </select>
              　净收益 <b>{pct(study.stress[cost])}</b>
            </label>
            <p style={{ marginTop: 12 }}>
              按相同平均总仓位缩放后，去掉择时的收益为{" "}
              {pct(study.matched[1]["等敞口累计%"])}
              。缩放使用事后平均值，只用于归因。
            </p>
          </>
        )}
        <small>
          V2 使用低位减速做多、高位减速做空。恒指高于 60 日线且至少 55% 成分站上
          20 日线才做多，低于 60 日线且占比不超过 45%
          才做空，其他情况空仓。历史复权和借券可得性存在误差。
        </small>
      </details>
    </section>
  );
}
