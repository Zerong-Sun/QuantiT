
import { deskSelection, pairLabel } from "./WatchPair";
import { useEffect, useMemo, useState } from "react";
import type { CrossEvent, OverlaySeries } from "./KLineChart";

type DrawnSeries = OverlaySeries & { indicator_id?: string };

type ParamSpec = {
  key: string;
  label: string;
  type: "int" | "float" | string;
  default: number;
  min?: number;
  max?: number;
  step?: number;
};

type IndicatorMeta = {
  id: string;
  family: number;
  name: string;
  pane: "main" | "sub" | string;
  default_on: boolean;
  params: ParamSpec[];
  explanation: string;
  uses_future_when?: string;
};

type ObservationPreset = {
  id: string;
  name: string;
  note: string;
  selection: TrendSelectionItem[];
};

type Catalog = {
  indicators: IndicatorMeta[];
  default_selection: string[];
  observation_presets?: ObservationPreset[];
  note: string;
};

const FALLBACK_PRESETS: ObservationPreset[] = [
  {
    id: "ema_8_30",
    name: "EMA 8/30",
    note: "",
    selection: [{ id: "ema", params: { fast: 8, slow: 30 } }],
  },
  {
    id: "sma_50_200",
    name: "SMA 50/200",
    note: "",
    selection: [{ id: "sma", params: { fast: 50, slow: 200 } }],
  },
  {
    id: "polyreg_60_2_savgol_41_2",
    name: "多项式 60/阶2 + SG 41/阶2",
    note: "",
    selection: [
      { id: "polyreg", params: { window: 60, degree: 2 } },
      { id: "savgol", params: { window: 41, degree: 2, causal: 1 } },
    ],
  },
];

const DISTINCT_COLORS = [
  "#1f6f54", "#2f5f9e", "#b06a1a", "#8a3f78", "#b23a32", "#1f7f8c", "#5d7a28", "#c46b2c",
  "#3d4f73", "#8d5a3c", "#3f51c6", "#d08900", "#0b7a55", "#8e2f9e", "#b4235a", "#2a4494",
  "#5f8f12", "#c45112", "#0c6b78", "#5a3aa8", "#2a7a36", "#d25a12", "#6d4c41", "#00695c",
  "#ad1457", "#4527a0", "#1565c0", "#ef6c00", "#558b2f", "#6a1b9a", "#00838f", "#c62828",
  "#283593", "#9e7b00", "#4e342e", "#00796b", "#7b1fa2", "#0277bd", "#e65100", "#33691e",
  "#880e4f", "#1a237e", "#bf360c", "#004d40", "#4a148c", "#01579b", "#827717", "#3e2723",
];

function recolorSeries(series: DrawnSeries[]): DrawnSeries[] {
  const used = new Set<string>();
  return series.map((item, index) => {
    let color = DISTINCT_COLORS[index % DISTINCT_COLORS.length];
    if (used.has(color)) {
      const free = DISTINCT_COLORS.find((c) => !used.has(c));
      if (free) color = free;
    }
    used.add(color);
    return { ...item, color };
  });
}

export type TrendSelectionItem = { id: string; params: Record<string, number> };

type ComputeResult = {
  series: OverlaySeries[];
  crosses: CrossEvent[];
  warnings?: string[];
};

function defaultsFor(meta: IndicatorMeta): Record<string, number> {
  const out: Record<string, number> = {};
  for (const p of meta.params) {
    out[p.key] = Number(p.default);
  }
  return out;
}

export function TrendLinePanel({
  market,
  symbol,
  interval,
  onResult,
  computeUrl,
  barVersion,
  watchPreset = "",
}: {
  market: string;
  symbol: string;
  interval: string;
  computeUrl?: string;
  barVersion?: string;
  watchPreset?: string;
  onResult: (result: ComputeResult | null, selection: TrendSelectionItem[]) => void;
}) {
  const [custom, setCustom] = useState(watchPreset.startsWith("pair_"));
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [enabled, setEnabled] = useState<Record<string, boolean>>({});
  const [params, setParams] = useState<Record<string, Record<string, number>>>({});
  const [showMarkers, setShowMarkers] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [warnings, setWarnings] = useState<string[]>([]);
  const [openHelp, setOpenHelp] = useState<string | null>(null);
  const [drawn, setDrawn] = useState<DrawnSeries[]>([]);

  useEffect(() => {
    let cancelled = false;
    fetch("/api/v1/trendlines/catalog")
      .then(async (res) => {
        if (!res.ok) throw new Error(await res.text());
        return res.json() as Promise<Catalog>;
      })
      .then((data) => {
        if (cancelled) return;
        setCatalog(data);
        const nextEnabled: Record<string, boolean> = {};
        const nextParams: Record<string, Record<string, number>> = {};
        const preset = watchPreset
          ? (data.observation_presets ?? FALLBACK_PRESETS).find(p => p.id === watchPreset)
          : undefined;
        for (const ind of data.indicators) {
          const option = preset?.selection.find(item => item.id === ind.id);
          nextEnabled[ind.id] = preset ? !!option : data.default_selection.includes(ind.id) || ind.default_on;
          nextParams[ind.id] = { ...defaultsFor(ind), ...option?.params };
        }
        setEnabled(nextEnabled);
        setParams(nextParams);
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)));
    return () => {
      cancelled = true;
    };
  }, [watchPreset]);

  const selection = useMemo(() => {
    if (!catalog) return [] as TrendSelectionItem[];
    if (custom) return deskSelection(watchPreset);
    return catalog.indicators
      .filter((ind) => enabled[ind.id])
      .map((ind) => ({ id: ind.id, params: params[ind.id] ?? defaultsFor(ind) }));
  }, [catalog, enabled, params, custom, watchPreset]);

  useEffect(() => {
    if (!catalog || !symbol) {
      onResult(null, []);
      setDrawn([]);
      return;
    }
    if (!selection.length) {
      setBusy(false); setWarnings([]); setError("");
      onResult({ series: [], crosses: [], warnings: [] }, selection);
      setDrawn([]);
      return;
    }
    const controller = new AbortController();
    setBusy(true);
    setError("");
    fetch(computeUrl ?? "/api/v1/trendlines/compute", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal: controller.signal,
      body: JSON.stringify(computeUrl ? { selection } : { market, symbol, interval, selection }),
    })
      .then(async (res) => {
        if (!res.ok) throw new Error(await res.text());
        return res.json() as Promise<ComputeResult>;
      })
      .then((data) => {
        if (controller.signal.aborted) return;
        setWarnings(data.warnings ?? []);
        const series = recolorSeries(data.series ?? []);
        setDrawn(series);
        onResult(
          {
            series,
            crosses: showMarkers ? data.crosses ?? [] : [],
            warnings: data.warnings,
          },
          selection,
        );
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : String(err));
        onResult(null, selection);
      })
      .finally(() => {
        if (!controller.signal.aborted) setBusy(false);
      });
    return () => controller.abort();
  }, [catalog, market, symbol, interval, JSON.stringify(selection), showMarkers, computeUrl, barVersion]);


  function restoreDefaults() {
    if (!catalog) return;
    const nextEnabled: Record<string, boolean> = {};
    const nextParams: Record<string, Record<string, number>> = {};
    for (const ind of catalog.indicators) {
      nextEnabled[ind.id] = catalog.default_selection.includes(ind.id) || ind.default_on;
      nextParams[ind.id] = defaultsFor(ind);
    }
    setEnabled(nextEnabled);
    setParams(nextParams);
  }

  function clearAll() {
    if (!catalog) return;
    const nextEnabled: Record<string, boolean> = {};
    for (const ind of catalog.indicators) nextEnabled[ind.id] = false;
    setEnabled(nextEnabled);
  }

  if (!catalog) {
    return <div className="trend-panel">{error ? <p role="alert">{error}</p> : <p className="hint">正在加载趋势线目录…</p>}</div>;
  }

  if (custom) return <div className="trend-panel">
    <strong>{pairLabel(watchPreset)}</strong>
    <button onClick={() => setCustom(false)}>切换到手动设置</button>
    {busy && <p>计算中…</p>}{error && <p role="alert">{error}</p>}
    {warnings.map(w => <p key={w}>{w}</p>)}
  </div>;

  return (
    <div className="trend-panel">
      <div className="trend-panel-head">
        <strong>趋势线</strong>
        <div className="trend-actions">
          <label className="trend-check">
            <input type="checkbox" checked={showMarkers} onChange={(e) => setShowMarkers(e.target.checked)} />
            交叉标记
          </label>
          <button type="button" className="trend-action" onClick={restoreDefaults}>恢复默认</button>
          <button type="button" className="trend-action" onClick={clearAll}>全部取消</button>
          {busy ? <span className="hint">计算中…</span> : null}
        </div>
      </div>
      <div className="trend-presets">
        <strong>观察组合</strong>
        <div className="trend-chips">
          {(catalog.observation_presets?.length ? catalog.observation_presets : FALLBACK_PRESETS).map((preset) => {
            const on = preset.selection.every((item) => {
              if (!enabled[item.id]) return false;
              const current = params[item.id] ?? {};
              return Object.entries(item.params).every(([key, value]) => Number(current[key]) === Number(value));
            });
            const presetColors = drawn.filter((line) =>
              preset.selection.some((item) => item.id === (line.indicator_id ?? "")),
            );
            return (
              <label key={preset.id} className={"trend-chip " + (on ? "on" : "")}>
                <input
                  type="checkbox"
                  checked={on}
                  onChange={(e) => {
                    const turnOn = e.target.checked;
                    setEnabled((prev) => {
                      const next = { ...prev };
                      for (const item of preset.selection) next[item.id] = turnOn;
                      return next;
                    });
                    if (turnOn) {
                      setParams((prev) => {
                        const next = { ...prev };
                        for (const item of preset.selection) {
                          next[item.id] = { ...(next[item.id] ?? {}), ...item.params };
                        }
                        return next;
                      });
                    }
                  }}
                />
                {on
                  ? presetColors.map((line) => (
                      <span key={line.id} className="trend-swatch" style={{ background: line.color }} title={line.label} />
                    ))
                  : null}
                <span>{preset.name}</span>
              </label>
            );
          })}
        </div>
      </div>
      {drawn.length ? (
        <ul className="trend-legend" aria-label="当前趋势线颜色">
          {drawn.map((item) => (
            <li key={item.id}>
              <span className="trend-swatch" style={{ background: item.color }} />
              {item.label}
            </li>
          ))}
        </ul>
      ) : null}
      {error ? <p role="alert" className="trend-error">{error}</p> : null}
      {warnings.length ? (
        <ul className="trend-warnings">
          {warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      ) : null}
      <div className="trend-list">
        {catalog.indicators.map((ind) => {
          const on = !!enabled[ind.id];
          return (
            <div key={ind.id} className={"trend-item " + (on ? "on" : "")}>
              <label className="trend-check">
                <input
                  type="checkbox"
                  checked={on}
                  onChange={(e) => setEnabled((prev) => ({ ...prev, [ind.id]: e.target.checked }))}
                />
                {on
                  ? drawn
                      .filter((line) => (line.indicator_id ?? "") === ind.id)
                      .map((line) => (
                        <span key={line.id} className="trend-swatch" style={{ background: line.color }} title={line.label} />
                      ))
                  : null}
                <span>
                  {ind.family}. {ind.name}
                </span>
              </label>
              <button type="button" className="linkish" onClick={() => setOpenHelp((v) => (v === ind.id ? null : ind.id))}>
                原理
              </button>
              {on ? (
                <div className="trend-params">
                  {ind.params.map((p) => (
                    <label key={p.key}>
                      {p.label}
                      <input
                        type="number"
                        value={params[ind.id]?.[p.key] ?? p.default}
                        min={p.min}
                        max={p.max}
                        step={p.step ?? (p.type === "float" ? 0.1 : 1)}
                        onChange={(e) => {
                          const value = Number(e.target.value);
                          setParams((prev) => ({
                            ...prev,
                            [ind.id]: { ...(prev[ind.id] ?? defaultsFor(ind)), [p.key]: value },
                          }));
                        }}
                      />
                    </label>
                  ))}
                </div>
              ) : null}
              {openHelp === ind.id ? (
                <p className="trend-help">
                  {ind.explanation}
                  {ind.uses_future_when ? " 注意：当 " + ind.uses_future_when + " 时可能用到未来数据。" : ""}
                </p>
              ) : null}
            </div>
          );
        })}
      </div>
    </div>
  );
}
