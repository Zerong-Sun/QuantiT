import { useEffect, useMemo, useRef } from "react";
import {
  createChart,
  type IChartApi,
  type ISeriesApi,
  type Time,
  type UTCTimestamp,
  type SeriesMarker,
} from "lightweight-charts";
import type { Bar } from "../types";

export type ChartPoint = { time: string; value: number };
export type OverlaySeries = {
  id: string;
  label: string;
  color: string;
  pane?: "main" | "sub";
  style?: "line" | "histogram" | "dots";
  points: ChartPoint[];
  uses_future?: boolean;
};
export type CrossEvent = {
  time: string;
  kind: "bullish" | "bearish" | string;
  label: string;
  direction?: "up" | "down" | string;
};

function toChartTime(time: string): Time {
  if (/^\d{4}-\d{2}-\d{2}$/.test(time)) {
    return time;
  }
  // Exchange-local wall time for regular-session candles and overlays.
  const ms = Date.parse(time.replace(/(?:-0[45]:00|[+]08:00)$/, "Z"));
  if (Number.isNaN(ms)) {
    return time;
  }
  return Math.floor(ms / 1000) as UTCTimestamp;
}

function mapPoints(points: ChartPoint[]) {
  return points
    .filter((p) => Number.isFinite(p.value))
    .map((p) => ({ time: toChartTime(p.time), value: p.value }));
}

export function KLineChart({
  bars,
  overlays = [],
  crosses = [],
  showCrossMarkers = true,
  viewKey = "",
}: {
  bars: Bar[];
  overlays?: OverlaySeries[];
  crosses?: CrossEvent[];
  showCrossMarkers?: boolean;
  viewKey?: string;
}) {
  const host = useRef<HTMLDivElement | null>(null);
  const subHost = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const subChartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const overlayRefs = useRef<Map<string, ISeriesApi<"Line"> | ISeriesApi<"Histogram">>>(new Map());
  const subOverlayRefs = useRef<Map<string, ISeriesApi<"Line"> | ISeriesApi<"Histogram">>>(new Map());

  const mainOverlays = useMemo(
    () => overlays.filter((o) => (o.pane ?? "main") === "main"),
    [overlays],
  );
  const subOverlays = useMemo(
    () => overlays.filter((o) => o.pane === "sub"),
    [overlays],
  );
  const fittedKey = useRef<string | null>(null);
  const subFittedKey = useRef<string | null>(null);

  useEffect(() => {
    if (!host.current) {
      return;
    }
    const chart = createChart(host.current, {
      layout: { background: { color: "#ffffff" }, textColor: "#6c7b73" },
      grid: { vertLines: { color: "#edf1ee" }, horzLines: { color: "#edf1ee" } },
      width: host.current.clientWidth,
      height: host.current.clientHeight,
      timeScale: { timeVisible: true, secondsVisible: false },
      rightPriceScale: { borderVisible: false },
    });
    const series = chart.addCandlestickSeries({
      upColor: "#24805d",
      downColor: "#b44e43",
      borderVisible: false,
      wickUpColor: "#24805d",
      wickDownColor: "#b44e43",
    });
    chartRef.current = chart;
    seriesRef.current = series;
    const onResize = () => {
      if (!host.current) return;
      chart.applyOptions({ width: host.current.clientWidth, height: host.current.clientHeight });
    };
    const observer = new ResizeObserver(onResize);
    observer.observe(host.current);
    return () => {
      observer.disconnect();
      chart.remove();
      chartRef.current = null;
      seriesRef.current = null;
      overlayRefs.current.clear();
      fittedKey.current = null;
    };
  }, []);

  useEffect(() => {
    if (!subOverlays.length) {
      if (subChartRef.current) {
        subChartRef.current.remove();
        subChartRef.current = null;
        subOverlayRefs.current.clear();
      }
      return;
    }
    if (!subHost.current) return;
    if (subChartRef.current) return;
    const chart = createChart(subHost.current, {
      layout: { background: { color: "#ffffff" }, textColor: "#6c7b73" },
      grid: { vertLines: { color: "#edf1ee" }, horzLines: { color: "#edf1ee" } },
      width: subHost.current.clientWidth,
      height: subHost.current.clientHeight,
      timeScale: { timeVisible: true, secondsVisible: false },
      rightPriceScale: { borderVisible: false },
    });
    subChartRef.current = chart;
    const observer = new ResizeObserver(() => {
      if (!subHost.current || !subChartRef.current) return;
      subChartRef.current.applyOptions({ width: subHost.current.clientWidth, height: subHost.current.clientHeight });
    });
    observer.observe(subHost.current);
    return () => {
      observer.disconnect();
      chart.remove();
      subChartRef.current = null;
      subOverlayRefs.current.clear();
      subFittedKey.current = null;
    };
  }, [subOverlays.length]);

  useEffect(() => {
    if (!seriesRef.current || !chartRef.current) return;
    const chartBefore = chartRef.current;
    const previousRange = chartBefore.timeScale().getVisibleLogicalRange();
    seriesRef.current.setData(
      bars.map((bar) => ({
        time: toChartTime(bar.time),
        open: bar.open,
        high: bar.high,
        low: bar.low,
        close: bar.close,
      })),
    );
    const chart = chartRef.current;
    const keep = new Set(mainOverlays.map((o) => o.id));
    for (const [id, series] of Array.from(overlayRefs.current.entries())) {
      if (!keep.has(id)) {
        chart.removeSeries(series);
        overlayRefs.current.delete(id);
      }
    }
    for (const overlay of mainOverlays) {
      let series = overlayRefs.current.get(overlay.id);
      if (!series) {
        if (overlay.style === "histogram") {
          series = chart.addHistogramSeries({ color: overlay.color, priceScaleId: "right" });
        } else {
          series = chart.addLineSeries({ color: overlay.color, lineWidth: 2, title: overlay.label, priceLineVisible: false, lastValueVisible: true });
        }
        overlayRefs.current.set(overlay.id, series);
      } else {
        series.applyOptions({ color: overlay.color, title: overlay.label });
      }
      series.setData(mapPoints(overlay.points));
    }
    if (showCrossMarkers) {
      const markers: SeriesMarker<Time>[] = crosses.map((c) => ({
        time: toChartTime(c.time),
        position: c.kind === "bullish" || c.direction === "up" ? "belowBar" : "aboveBar",
        color: c.kind === "bullish" || c.direction === "up" ? "#24805d" : "#b44e43",
        shape: c.kind === "bullish" || c.direction === "up" ? "arrowUp" : "arrowDown",
        text: "",
      }));
      seriesRef.current.setMarkers(markers);
    } else {
      seriesRef.current.setMarkers([]);
    }
    if (!bars.length) return;
    if (fittedKey.current !== viewKey) {
      chart.timeScale().fitContent();
      fittedKey.current = viewKey;
    } else if (previousRange) {
      chart.timeScale().setVisibleLogicalRange(previousRange);
    }
  }, [bars, mainOverlays, crosses, showCrossMarkers, viewKey]);

  useEffect(() => {
    const chart = subChartRef.current;
    if (!chart) return;
    const previousRange = chart.timeScale().getVisibleLogicalRange();
    const keep = new Set(subOverlays.map((o) => o.id));
    for (const [id, series] of Array.from(subOverlayRefs.current.entries())) {
      if (!keep.has(id)) {
        chart.removeSeries(series);
        subOverlayRefs.current.delete(id);
      }
    }
    for (const overlay of subOverlays) {
      let series = subOverlayRefs.current.get(overlay.id);
      if (!series) {
        if (overlay.style === "histogram") {
          series = chart.addHistogramSeries({ color: overlay.color });
        } else {
          series = chart.addLineSeries({ color: overlay.color, lineWidth: 2, title: overlay.label, priceLineVisible: false });
        }
        subOverlayRefs.current.set(overlay.id, series);
      } else {
        series.applyOptions({ color: overlay.color, title: overlay.label });
      }
      series.setData(mapPoints(overlay.points));
    }
    if (!bars.length) return;
    if (subFittedKey.current !== viewKey) {
      chart.timeScale().fitContent();
      subFittedKey.current = viewKey;
    } else if (previousRange) {
      chart.timeScale().setVisibleLogicalRange(previousRange);
    }
  }, [subOverlays, bars, viewKey]);

  return (
    <div className="chart-stack">
      <div className="chart-host" ref={host} />
      {subOverlays.length ? <div className="chart-host chart-host-sub" ref={subHost} /> : null}
    </div>
  );
}
