import { useEffect, useState } from "react";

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
  if (w && !w.error && (!scan(w) || ![w.rows, w.orders, w.holds, w.trades].every(list))) {
    fields.wheel = { error: "轮证快照格式异常" };
  }
}

// Reading a published snapshot must never trigger a strategy evaluation.
export function usePaperReport<T>(path: string, enabled = true) {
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
  }, [path, enabled]);
  return { data, error };
}
