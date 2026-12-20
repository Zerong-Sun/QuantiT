import type {
  Account,
  Bar,
  Instrument,
  Market,
  Note,
  Order,
  Position,
  Quote,
  SignalBundle,
  Strategy,
  Trade,
  Runner,
  PortfolioOverview,
  CloseloopStatus,
  CloseloopLibraryRow,
  CloseloopTraceRow,
  StrategyExperimentReport,
} from "./types";
import { assertJsonResponse } from "./jsonResponse";

async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(path, { signal });
  const bodyText = await res.text();
  assertJsonResponse(res.headers.get("content-type"), bodyText);
  if (!res.ok) {
    throw new Error(formatApiError(bodyText, res.status));
  }
  return JSON.parse(bodyText) as T;
}

function formatApiError(detail: string, status: number): string {
  try {
    const body = JSON.parse(detail) as { detail?: unknown };
    if (body.detail === "Not Found") {
      return "请求的接口不存在，请刷新页面后重试。";
    }
    if (typeof body.detail === "string" && body.detail.trim()) {
      return body.detail;
    }
  } catch {
    /* raw text */
  }
  return detail || `HTTP ${status}`;
}

export const api = {
  markets: () => getJson<Market[]>("/api/v1/markets"),
  search: (market: string, q: string, signal?: AbortSignal) =>
    getJson<Instrument[]>(`/api/v1/search?market=${encodeURIComponent(market)}&q=${encodeURIComponent(q)}`, signal),
  instrument: (market: string, symbol: string, signal?: AbortSignal) =>
    getJson<Instrument>(
      `/api/v1/instrument?market=${encodeURIComponent(market)}&symbol=${encodeURIComponent(symbol)}`, signal,
    ),
  quote: (market: string, symbol: string, signal?: AbortSignal) =>
    getJson<Quote>(`/api/v1/quote?market=${encodeURIComponent(market)}&symbol=${encodeURIComponent(symbol)}`, signal),
  bars: (market: string, symbol: string, interval: string, signal?: AbortSignal) =>
    getJson<Bar[]>(
      `/api/v1/bars?market=${encodeURIComponent(market)}&symbol=${encodeURIComponent(symbol)}&interval=${encodeURIComponent(interval)}`, signal,
    ),
  accounts: () => getJson<Account[]>("/api/v1/accounts"),
  positions: (market?: string) =>
    getJson<Position[]>(market ? `/api/v1/positions?market=${encodeURIComponent(market)}` : "/api/v1/positions"),
  portfolio: (signal?: AbortSignal) => getJson<PortfolioOverview>("/api/v1/portfolio", signal),
  orders: (market?: string) =>
    getJson<Order[]>(market ? `/api/v1/orders?market=${encodeURIComponent(market)}` : "/api/v1/orders"),
  trades: (market?: string) =>
    getJson<Trade[]>(market ? `/api/v1/trades?market=${encodeURIComponent(market)}` : "/api/v1/trades"),
  strategies: (market?: string) =>
    getJson<Strategy[]>(
      market ? `/api/v1/strategies?market=${encodeURIComponent(market)}` : "/api/v1/strategies",
    ),
  signals: (market: string, symbol: string, signal?: AbortSignal) =>
    getJson<SignalBundle>(
      `/api/v1/signals?market=${encodeURIComponent(market)}&symbol=${encodeURIComponent(symbol)}`, signal,
    ),
  notes: () => getJson<Note[]>("/api/v1/notes"),
  addNote: async (body: { body: string; market_id?: string | null; symbol?: string | null }) => {
    const res = await fetch("/api/v1/notes", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) {
      throw new Error(await res.text());
    }
    return res.json() as Promise<Note>;
  },
  deleteNote: async (id: number) => {
    const res = await fetch(`/api/v1/notes/${id}`, { method: "DELETE" });
    if (!res.ok) {
      throw new Error(await res.text());
    }
  },
  placeOrder: async (body: {
    market: string;
    symbol: string;
    side: string;
    quantity: number;
    rationale?: string;
  }) => {
    const res = await fetch("/api/v1/orders", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) {
      throw new Error(await res.text());
    }
    return res.json() as Promise<Order>;
  },
  runner: () => getJson<Runner>("/api/v1/runner"),
  runnerStart: async () => {
    const res = await fetch("/api/v1/runner/start", { method: "POST" });
    if (!res.ok) throw new Error(await res.text());
    return res.json() as Promise<Runner>;
  },
  runnerStop: async () => {
    const res = await fetch("/api/v1/runner/stop", { method: "POST" });
    if (!res.ok) throw new Error(await res.text());
    return res.json() as Promise<Runner>;
  },
  runnerTick: async () => {
    const res = await fetch("/api/v1/runner/tick", { method: "POST" });
    if (!res.ok) throw new Error(await res.text());
    return res.json() as Promise<Runner>;
  },
  closeloopStatus: () => getJson<CloseloopStatus>("/api/v1/closeloop/status"),
  strategyExperiments: () => getJson<StrategyExperimentReport>("/api/v1/closeloop/experiments"),
  closeloopLibrary: () => getJson<CloseloopLibraryRow[]>("/api/v1/closeloop/library"),
  closeloopTrace: (limit = 50) =>
    getJson<CloseloopTraceRow[]>(`/api/v1/closeloop/trace?limit=${encodeURIComponent(String(limit))}`),
  closeloopStart: async () => {
    const res = await fetch("/api/v1/closeloop/start", { method: "POST" });
    if (!res.ok) throw new Error(await res.text());
    return res.json() as Promise<CloseloopStatus>;
  },
  closeloopStop: async () => {
    const res = await fetch("/api/v1/closeloop/stop", { method: "POST" });
    if (!res.ok) throw new Error(await res.text());
    return res.json() as Promise<CloseloopStatus>;
  },
  closeloopStep: async () => {
    const res = await fetch("/api/v1/closeloop/step", { method: "POST" });
    if (!res.ok) throw new Error(await res.text());
    return res.json() as Promise<CloseloopStatus>;
  },
};
