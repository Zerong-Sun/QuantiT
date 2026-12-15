import { useEffect, useState } from "react";

export type InstrumentProfile = {
  market: string;
  symbol: string;
  name: string;
  asset_class: string;
  industry?: string | null;
  summary?: string | null;
  summary_source?: string | null;
  main_business?: string | null;
  main_business_source?: string | null;
  main_business_segments?: { name: string; revenue_ratio: number | null; period: string }[];
  hotspots?: { title: string; time: string; source: string; url: string; snippet?: string }[];
  hotspot_concepts?: { name: string; heat: number; time?: string }[];
  hotspots_source?: string | null;
  unavailable?: { field: string; reason: string }[];
  notes?: string[];
  cached?: boolean;
};

function Field({
  label,
  value,
  source,
  missingReason,
}: {
  label: string;
  value?: string | null;
  source?: string | null;
  missingReason?: string;
}) {
  return (
    <div className="inst-profile-field">
      <h4>{label}</h4>
      {value ? (
        <>
          <p>{value}</p>
          {source ? <p className="hint">来源：{source}</p> : null}
        </>
      ) : (
        <p className="hint warn">暂无{missingReason ? `（${missingReason}）` : ""}</p>
      )}
    </div>
  );
}

export function InstrumentProfileCard({
  market,
  symbol,
}: {
  market: string;
  symbol: string;
}) {
  const [data, setData] = useState<InstrumentProfile | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!market || !symbol) {
      setData(null);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError("");
    const url =
      "/api/v1/instrument/profile?market=" +
      encodeURIComponent(market) +
      "&symbol=" +
      encodeURIComponent(symbol);
    fetch(url, { signal: controller.signal })
      .then(async (res) => {
        if (!res.ok) throw new Error(await res.text());
        return res.json() as Promise<InstrumentProfile>;
      })
      .then((payload) => {
        setData(payload);
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setData(null);
        setError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [market, symbol]);

  const unavailable = data?.unavailable ?? [];
  const reasonFor = (field: string) =>
    unavailable.find((u) => u.field === field)?.reason;

  return (
    <section className="inst-profile" aria-label="公司资料">
      <header className="inst-profile-head">
        <strong>公司资料</strong>
        <span className="hint">
          {loading ? "加载中…" : data?.cached ? "缓存" : "实时拉取"} · 无编造；拿不到就标暂无
        </span>
      </header>
      {error ? (
        <p className="hint warn" role="alert">
          资料接口失败：{error}
        </p>
      ) : null}
      {!error && !loading && !data ? <p className="hint">暂无资料</p> : null}
      {data ? (
        <div className="inst-profile-grid">
          <div className="inst-profile-meta">
            <span>{data.name || data.symbol}</span>
            <span>{data.asset_class}</span>
            <span>{data.industry || "行业：暂无"}</span>
          </div>
          {(data.notes ?? []).map((note) => (
            <p key={note} className="hint">
              {note}
            </p>
          ))}
          <Field
            label="公司简介"
            value={data.summary}
            source={data.summary_source}
            missingReason={reasonFor("summary")}
          />
          <Field
            label="主营业务"
            value={data.main_business}
            source={data.main_business_source}
            missingReason={reasonFor("main_business") || reasonFor("main_business_segments")}
          />
          {data.main_business_segments && data.main_business_segments.length ? (
            <div className="inst-profile-field">
              <h4>主营构成</h4>
              <ul className="inst-profile-segs">
                {data.main_business_segments.map((s) => (
                  <li key={s.period + s.name}>
                    {s.name}
                    {s.revenue_ratio == null ? "" : ` · 收入占比 ${(s.revenue_ratio * 100).toFixed(1)}%`}
                    {s.period ? ` · ${s.period}` : ""}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          <div className="inst-profile-field">
            <h4>近期热点</h4>
            {data.hotspot_concepts && data.hotspot_concepts.length ? (
              <p className="inst-profile-concepts">
                {data.hotspot_concepts.map((c) => c.name + (c.heat ? "(" + c.heat + ")" : "")).join(" · ")}
              </p>
            ) : null}
            {data.hotspots && data.hotspots.length ? (
              <ul className="inst-profile-news">
                {data.hotspots.map((h) => (
                  <li key={h.title + h.time}>
                    {h.url ? (
                      <a href={h.url} target="_blank" rel="noreferrer">
                        {h.title}
                      </a>
                    ) : (
                      <span>{h.title}</span>
                    )}
                    <span className="hint">
                      {[h.time, h.source].filter(Boolean).join(" · ")}
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="hint warn">
                暂无{reasonFor("hotspots") || reasonFor("hotspot_concepts") ? `（${reasonFor("hotspots") || reasonFor("hotspot_concepts")}）` : ""}
              </p>
            )}
            {data.hotspots_source ? <p className="hint">来源：{data.hotspots_source}</p> : null}
          </div>
        </div>
      ) : null}
    </section>
  );
}
