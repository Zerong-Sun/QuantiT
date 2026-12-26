import { useEffect, useState } from "react";
import type { WheelData } from "./Wheel";

type HkScan = { day: string; stamp: string };

// The scheduler may publish a previous session's close after a restart.
export function hkScanTime(scan?: HkScan) {
  if (!scan?.stamp) return "待更新";
  return scan.stamp.startsWith(scan.day + " ")
    ? scan.stamp
    : `交易日 ${scan.day} · 补录于 ${scan.stamp}`;
}

export function oldHkScan(scan: HkScan) {
  if (!scan.stamp.startsWith(scan.day + " ")) return true;
  const ms = Date.parse(scan.stamp.replace(" ", "T") + "+08:00");
  return !Number.isFinite(ms) || Date.now() - ms > 75 * 60_000;
}

export function isDay(day: unknown): day is string {
  return typeof day === "string" && /^\d{4}-\d\d-\d\d$/.test(day) &&
    Number.isFinite(Date.parse(day)) && new Date(day).toISOString().slice(0, 10) === day;
}

// The AA ledger and the stock scan share a file, but can fail independently.
// Validate prices before formatting or computing a return from a partial ledger.
function validWheel(w: WheelData) {
  const positive = (n: number) => Number.isFinite(n) && n > 0;
  const code = (s: string) => typeof s === "string" && /^\d+$/.test(s);
  const order = (x: WheelData["orders"][number]) =>
    code(x.code) && code(x.stock) && [1, -1].includes(x.side) &&
    Number.isInteger(x.qty) && x.qty > 0 && isDay(x.expiry) &&
    (x.price == null || positive(x.price)) &&
    (x.exit_policy == null ||
      (x.exit_policy === "call_flex10" && x.side === 1 && isDay(x.deadline)));
  const holding = (x: WheelData["holds"][number]) =>
    order(x) && isDay(x.entry) && Number.isInteger(x.age) && x.age > 0 &&
    positive(x.mark) && positive(x.buy) && (x.peak == null || positive(x.peak)) &&
    (x.exit_reason == null || (["stop", "trail", "limit"].includes(x.exit_reason) && isDay(x.exit_signal))) &&
    (x.exit_delay == null || (Number.isInteger(x.exit_delay) && x.exit_delay >= 0)) &&
    [x.stale, x.reconstructed].every(v => v == null || typeof v === "boolean");
  return isDay(w.day) && Number.isFinite(Date.parse(w.stamp.replace(" ", "T") + "+08:00")) &&
    Number.isFinite(w.equity) && (w.call_missed == null || typeof w.call_missed === "boolean") &&
    w.rows.length > 0 && w.rows.every(x => code(x.stock) && [1, 0, -1].includes(x.side) &&
      Number.isFinite(x.move) && Number.isFinite(x.ratio) && typeof x.asof === "string") &&
    w.orders.every(order) && w.holds.every(holding) &&
    w.trades.every(x => holding(x) && isDay(x.exit) && positive(x.sell) && Number.isFinite(x.pnl));
}

// The paper endpoints return local JSON as-is. An incomplete report must
// not blank the overview or turn a missing list into a zero-signal claim.
function checkPaperSnapshot(path: string, body: unknown) {
  if (path !== "hk-auto" && path !== "us-auto") return;
  if (!body || typeof body !== "object" || !("report" in body)) throw Error();
  const report = body.report;
  if (report === null) return; // No publication yet.
  if (!report || typeof report !== "object") throw Error();
  const fields = report as Record<string, unknown>;
  const scan = (s: Record<string, unknown>) =>
    typeof s.day === "string" && typeof s.stamp === "string" &&
    typeof s.final === "boolean";
  const list = (v: unknown) =>
    Array.isArray(v) && v.every((row) => row && typeof row === "object");
  if (
    !scan(fields) || !Array.isArray(fields.slots) ||
    ![fields.picks, fields.history, fields.holds, fields.trades].every(list)
  ) throw Error();
  if (path !== "hk-auto") return;
  if (
    !Array.isArray(fields.nav) || !fields.nav.length ||
    ![fields.entries, fields.exits, fields.nav].every(list)
  ) throw Error();
  const w = fields.wheel as Record<string, unknown> | undefined;
  if (w != null) {
    if (typeof w.error === "string" && w.error.trim()) {
      fields.wheel = { error: w.error };
    } else if (w.error || !scan(w) || ![w.rows, w.orders, w.holds, w.trades].every(list) ||
      !validWheel(fields.wheel as WheelData)) {
      fields.wheel = { error: "轮证快照格式异常" };
    }
  }
}

// Reading a published snapshot must never trigger a strategy evaluation.
export function usePaperReport<T>(path: string, enabled = true, validate?: (value: T) => boolean) {
  const [data, set] = useState<T>();
  const [error, fail] = useState(false);
  useEffect(() => {
    if (!enabled) return;
    let disposed = false;
    let active: AbortController | undefined;
    async function load() {
      if (active || document.hidden) return;
      const controller = new AbortController();
      active = controller;
      const timeout = window.setTimeout(() => controller.abort(), 15000);
      try {
        const res = await fetch("/api/v1/" + path, {
          cache: "no-store",
          signal: controller.signal,
        });
        if (!res.ok) throw Error();
        const body = await res.json();
        checkPaperSnapshot(path, body);
        if (validate && !validate(body)) throw Error();
        if (!disposed) {
          set(body);
          fail(false);
        }
      } catch {
        if (!disposed) fail(true);
      } finally {
        window.clearTimeout(timeout);
        active = undefined;
      }
    }
    void load();
    const timer = window.setInterval(load, 30000);
    document.addEventListener("visibilitychange", load);
    return () => {
      disposed = true;
      active?.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", load);
    };
  }, [path, enabled, validate]);
  return { data, error };
}
