import { useEffect, useState } from "react";

type Member = {
  symbol: string; name: string; sector: string; rationale: string; disclosure_url: string;
  quality_ok?: boolean; financial_fresh?: boolean; quality_reason: string;
  discount?: number | null; volatility?: number | null; action?: string; reason?: string;
  price_date?: string | null; report_date?: string | null;
  sector_name?: string; quality_tier?: string; range_position?: number | null;
  audit_opinion?: string; pledge_ratio?: number | null; risk_reason?: string;
};
type Pool = { asof: string; candidate_count: number; qualified_count: number; rows: Member[]; note: string };
const percent = (n?: number | null) => n == null || !Number.isFinite(n) ? "—" : `${(n * 100).toFixed(1)}%`;
const sectors: Record<string, string> = { appliances: "家电", auto_parts: "汽车零部件", building_products: "建筑材料",
  alcohol: "酒类", food: "食品", utilities: "电力", banks: "银行", pharma: "医药", grid_equipment: "电网设备", transport: "运输" };

export function CNQualityPool() {
  const [pool, setPool] = useState<Pool | null>(null);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [sector, setSector] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(0);
  const filtered = (pool?.rows ?? []).filter(r =>
    `${r.name} ${r.symbol}`.includes(search.trim()) && (!sector || r.sector === sector) &&
    (!status || (Boolean(r.quality_ok && r.financial_fresh) === (status === "qualified"))));
  const pages = Math.max(1, Math.ceil(filtered.length / 25));
  const shownPage = Math.min(page, pages - 1);
  useEffect(() => {
    const abort = new AbortController();
    const load = async () => {
      try {
        const response = await fetch("/api/v1/cn-quality", { signal: abort.signal });
        if (!response.ok) throw new Error(`质量池暂不可用（${response.status}）`);
        const value = await response.json() as Pool;
        if (!abort.signal.aborted) { setPool(value); setError(""); }
      } catch (e) {
        if (!abort.signal.aborted) setError(e instanceof Error ? e.message : "质量池加载失败");
      }
    };
    void load();
    const timer = window.setInterval(() => void load(), 60000);
    return () => { abort.abort(); window.clearInterval(timer); };
  }, []);
  return <section className="cn-quality-pool">
    <h4>质量候选池与当期准入</h4>
    {error && <p role="alert">{error}</p>}
    {!pool ? <p>正在核对财务与估值数据…</p> : <>
      <p>{pool.asof} · {pool.candidate_count} 家候选 · {pool.qualified_count} 家通过当期准入检查</p>
      <p className="hint">{pool.note} 缺少证据时显示“—”，不代表零风险。</p>
      <div style={{ display: "flex", gap: 12, flexWrap: "wrap", marginBottom: 12 }}>
        <input aria-label="搜索公司或代码" placeholder="搜索公司或代码" value={search} onChange={e => { setSearch(e.target.value); setPage(0); }} />
        <select aria-label="行业筛选" value={sector} onChange={e => { setSector(e.target.value); setPage(0); }}>
          <option value="">全部行业</option>
          {[...new Map(pool.rows.map(r => [r.sector, r.sector_name ?? sectors[r.sector] ?? r.sector])).entries()].map(([key, name]) => <option key={key} value={key}>{name}</option>)}
        </select>
        <select aria-label="准入筛选" value={status} onChange={e => { setStatus(e.target.value); setPage(0); }}>
          <option value="">全部候选</option><option value="qualified">准入通过</option><option value="review">待核查 / 未通过</option>
        </select>
      </div>
      <div style={{ overflowX: "auto" }}><table>
        <thead><tr><th>公司 / 行业</th><th>准入核查</th><th>区间位置</th><th>估值折价</th><th>当前评估</th></tr></thead>
        <tbody>{filtered.slice(shownPage * 25, (shownPage + 1) * 25).map(row => <tr key={row.symbol}>
          <td><a href={row.disclosure_url} target="_blank" rel="noreferrer">{row.name}</a><br />
            <small>{row.symbol.slice(0, 6)} · {row.sector_name ?? sectors[row.sector] ?? row.sector}</small></td>
          <td>{row.quality_ok && row.financial_fresh ? `准入通过 · ${row.quality_tier ?? ""}` : "待核查 / 未通过"}
            <details><summary>依据</summary><p>{row.quality_reason}</p><p>{row.rationale}</p>
              {row.risk_reason && <p>{row.risk_reason}</p>}
              {row.audit_opinion && <p>审计：{row.audit_opinion === "standard" ? "无保留意见" : row.audit_opinion === "nonstandard" ? "非标，需复核" : "证据缺失"} · 总股本质押：{row.pledge_ratio == null ? "—" : `${row.pledge_ratio.toFixed(1)}%`}</p>}
              <small>财报期：{row.report_date ?? "缺失"} · 行情：{row.price_date ?? "缺失"}</small></details></td>
          <td>{percent(row.range_position)}</td><td>{percent(row.discount)}</td>
          <td>{row.reason ?? "等待数据"}</td>
        </tr>)}</tbody>
      </table></div>
      <p>筛选结果 {filtered.length} 家 · 第 {shownPage + 1} / {pages} 页　
        <button disabled={shownPage === 0} onClick={() => setPage(shownPage - 1)}>上一页</button>{" "}
        <button disabled={shownPage + 1 >= pages} onClick={() => setPage(shownPage + 1)}>下一页</button>
      </p>
    </>}
  </section>;
}
