import { useEffect, useMemo, useState } from "react";
import { KLineChart, type CrossEvent, type OverlaySeries } from "./KLineChart";
import { TrendLinePanel } from "./TrendLinePanel";
import type { Bar } from "../types";

type IndexMeta = {
  id: string;
  name: string;
  region: string;
  primary_symbol: string;
  primary_kind: string;
  fallback_symbol?: string | null;
  fallback_kind?: string | null;
  fallback_note?: string | null;
};

type IndexBars = {
  id: string;
  name: string;
  region: string;
  symbol: string;
  kind: string;
  is_etf: boolean;
  bars: Bar[];
  notes: string[];
  count: number;
  first: string | null;
  last: string | null;
};

export function IndicesPage() {
  const [list, setList] = useState<IndexMeta[]>([]);
  const [selected, setSelected] = useState("spx");
  const [payload, setPayload] = useState<IndexBars | null>(null);
  const [error, setError] = useState("");
  const [overlays, setOverlays] = useState<OverlaySeries[]>([]);
  const [crosses, setCrosses] = useState<CrossEvent[]>([]);

  useEffect(() => {
    fetch("/api/v1/indices")
      .then(async (res) => {
        if (!res.ok) throw new Error(await res.text());
        return res.json();
      })
      .then((data) => {
        const rows = (data.indices ?? []) as IndexMeta[];
        setList(rows);
        if (rows.length && !rows.some((r) => r.id === selected)) {
          setSelected(rows[0].id);
        }
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)));
  }, []);

  useEffect(() => {
    if (!selected) return;
    const controller = new AbortController();
    setError("");
    setPayload(null);
    setOverlays([]);
    setCrosses([]);
    fetch("/api/v1/indices/" + encodeURIComponent(selected) + "/bars", { signal: controller.signal })
      .then(async (res) => {
        if (!res.ok) throw new Error(await res.text());
        return res.json() as Promise<IndexBars>;
      })
      .then((data) => setPayload(data))
      .catch((err) => {
        if (!controller.signal.aborted) setError(err instanceof Error ? err.message : String(err));
      });
    return () => controller.abort();
  }, [selected]);

  const meta = useMemo(() => list.find((x) => x.id === selected) ?? null, [list, selected]);

  return (
    <main className="indices-page">
      <header className="indices-hero">
        <div>
          <p className="eyebrow">BENCHMARKS</p>
          <h1>指数看板</h1>
        </div>
      </header>
      {error ? <p className="global-error" role="alert">{error}</p> : null}
      <div className="indices-layout">
        <aside className="indices-list" aria-label="指数列表">
          {list.map((item) => (
            <button
              key={item.id}
              className={item.id === selected ? "active" : ""}
              onClick={() => setSelected(item.id)}
            >
              <strong>{item.name}</strong>
              <span>{item.region} · {item.primary_symbol}</span>
            </button>
          ))}
        </aside>
        <section className="indices-main">
          <div className="indices-meta">
            <h2>{payload?.name ?? meta?.name ?? "读取中…"}</h2>
            <p>
              代码 {payload?.symbol ?? meta?.primary_symbol ?? "—"}
              {" · "}
              {payload?.is_etf ? "ETF 替代" : "指数本身"}
              {" · "}
              {payload?.count ?? 0} 根K线
              {payload?.first && payload?.last ? " · " + payload.first + " 至 " + payload.last : ""}
            </p>
            {payload?.is_etf ? <p className="trend-note">当前不是指数点位，而是 ETF {payload.symbol}。</p> : null}
            {(payload?.notes ?? []).map((n) => (
              <p key={n} className="hint">{n}</p>
            ))}
          </div>
          <div className="indices-chart-card">
            {payload?.bars?.length ? (
              <KLineChart bars={payload.bars} overlays={overlays} crosses={crosses} viewKey={payload.id} />
            ) : (
              <div className="observatory-empty">暂无可用K线。</div>
            )}
          </div>
          {payload?.bars?.length ? (
            <TrendLinePanel
              market={(payload.region || meta?.region) === "US" ? "us" : (payload.region || meta?.region) === "HK" ? "hk" : "cn"}
              symbol={payload.symbol}
              interval="1d"
              computeUrl={"/api/v1/indices/" + encodeURIComponent(payload.id) + "/trendlines"}
              onResult={(result) => {
                setOverlays(result?.series ?? []);
                setCrosses(result?.crosses ?? []);
              }}
            />
          ) : null}
        </section>
      </div>
    </main>
  );
}
