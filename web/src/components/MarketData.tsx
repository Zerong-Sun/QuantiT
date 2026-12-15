import { useEffect, useState } from "react";

type Source = { venue:string; source:string; basis:string; symbols:number; bars:number; oldest:string; latest:string; updated:string };
type Study = { start:string; end:string; asof:string; split:string; early:number; late:number; source:string; basis:string;
  rows: { name:string; early:number|null; late:number|null }[] };
const venues: Record<string,string> = {cn:"A 股", hk:"港股", us:"美股"};

function useData<T>(url:string) {
  const [data,setData] = useState<T>();
  const [error,setError] = useState("");
  const [version,retry] = useState(0);
  useEffect(() => {
    const ctrl = new AbortController();
    setError(""); setData(undefined);
    fetch("/api/v1/data/" + url, {signal:ctrl.signal}).then(async res => {
      const value = await res.json();
      if (!res.ok) throw Error(value.detail || "暂时无法读取");
      if (!ctrl.signal.aborted) setData(value);
    }).catch(e => { if (!ctrl.signal.aborted) setError(String(e)); });
    return () => ctrl.abort();
  }, [url,version]);
  return {data, error, reload:() => retry(i => i+1)};
}

export function Coverage() {
  const {data,error,reload} = useData<{sources: Source[]}>("coverage");
  return <main className="overview-page watch-page">
    <div className="page-heading"><div><p className="eyebrow">DAILY DATA</p><h1>本地日线数据库</h1>
      <p>按来源单独存储。标的可有多个来源，数量不可直接相加。逐日历史另需原始价格、分红及拆股记录。</p></div>
      <button onClick={reload}>刷新统计</button></div>
    {error && <p role="alert">{error}</p>}
    {!data && !error && <p>读取覆盖范围…</p>}
    {data && !data.sources.length && <p>尚无缓存，查看行情后会自动保存。</p>}
    <div className="obs-watchlist-table-wrap"><table className="obs-watchlist-table">
      <thead><tr>{["市场","数据源","价格口径","标的数","日线条数","各标的最后交易日范围","最近入库（本地时间）"].map(x=><th key={x}>{x}</th>)}</tr></thead>
      <tbody>{data?.sources.map(r => <tr key={r.venue+r.source}>
        <td>{venues[r.venue]}</td><td>{r.source}</td><td>{r.basis}</td><td>{r.symbols}</td><td>{r.bars.toLocaleString()}</td>
        <td>{r.oldest} 至 {r.latest}</td><td>{new Date(r.updated.replace(" ","T")+"Z").toLocaleString("zh-CN")}</td>
      </tr>)}</tbody></table></div>
  </main>;
}

export function Compare() {
  const [market,setMarket] = useState("us");
  const [symbol,setSymbol] = useState("JNJ");
  const [horizon,setHorizon] = useState("5");
  const [args,submit] = useState({market,symbol,horizon});
  const {data,error,reload} = useData<Study>("compare?" + new URLSearchParams(args));
  return <main className="overview-page watch-page">
    <p className="eyebrow">SIGNAL RESEARCH</p><h1>趋势与因子检验</h1>
    <p>比较同一标的的趋势线差值、动量和低波动因子。用当日收盘信号检验下一开盘起的收益，按时间分段计算秩相关系数（Rank IC）。</p>
    <form className="watch-tools" onSubmit={e=>{e.preventDefault();submit({market,symbol:symbol.trim().toUpperCase(),horizon});reload();}}>
      <select aria-label="检验市场" value={market} onChange={e=>{setMarket(e.target.value);setSymbol(({cn:"600519.SS",hk:"0700.HK",us:"JNJ"} as Record<string,string>)[e.target.value]);}}>
        {Object.entries(venues).map(([id,label])=><option key={id} value={id}>{label}</option>)}</select>
      <input aria-label="检验代码" value={symbol} required onChange={e=>setSymbol(e.target.value)}/>
      <select aria-label="收益周期" value={horizon} onChange={e=>setHorizon(e.target.value)}>
        {[1,5,20].map(n=><option key={n} value={n}>{n} 个交易日</option>)}</select>
      <button>运行检验</button>
    </form>
    {error && <p role="alert">{error}</p>}
    {!data && !error && <p>计算中…</p>}
    {data && <><h2>{args.symbol} · {args.horizon} 日</h2>
      <p>{data.source} · {data.basis} · 日线截至 {data.asof} · 信号样本 {data.start} 至 {data.end}，后段从 {data.split} 开始。</p>
      <div className="obs-watchlist-table-wrap"><table className="obs-watchlist-table">
        <thead><tr><th>候选信号</th><th>前段 IC（{data.early} 条）</th><th>后段 IC（{data.late} 条）</th></tr></thead>
        <tbody>{data.rows.map(r=><tr key={r.name}><td>{r.name}</td><td>{r.early ?? "—"}</td><td>{r.late ?? "—"}</td></tr>)}</tbody>
      </table></div>
      <p className="hint">正值代表信号越高，随后收益通常越高。窗口可能重叠，未扣成本。该检验只用于初筛，不会修改策略或下单。</p></>}
  </main>;
}
