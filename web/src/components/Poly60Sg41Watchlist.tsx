import { useEffect, useMemo, useState } from "react";
import { POLY60_SG41_WATCHLIST, type WatchlistRow } from "../data/poly60Sg41Watchlist";
import { marketUi } from "../markets/config";

function pct(x: number | null | undefined): string {
  if (x == null || Number.isNaN(x)) return "—";
  const v = 100 * x;
  const sign = v > 0 ? "+" : "";
  return sign + v.toFixed(1) + "%";
}

function tone(x: number | null | undefined): string {
  if (x == null || Number.isNaN(x)) return "";
  if (x > 0) return "pos";
  if (x < 0) return "neg";
  return "";
}

type SignalRow = {
  market: string;
  symbol: string;
  asof: string | null;
  action: "buy" | "sell" | "none" | string;
  action_label: string;
  gap_label?: string | null;
  basis: string;
  error?: string | null;
};

type Props = {
  currentSymbol: string;
  currentMarket: string;
  disabled?: boolean;
  onOpen: (book: string, symbol: string) => void;
};

export function Poly60Sg41Watchlist({ currentSymbol, currentMarket, disabled, onOpen }: Props) {
  const data = POLY60_SG41_WATCHLIST;
  const [tab, setTab] = useState<"cn" | "short">("cn");
  const [filter, setFilter] = useState<"all" | "us" | "hk" | "cn">("all");
  const [signals, setSignals] = useState<Record<string, SignalRow>>({});
  const [signalRuleNote, setSignalRuleNote] = useState("");
  const [signalError, setSignalError] = useState("");
  const [signalLoading, setSignalLoading] = useState(false);

  const rows = useMemo(() => {
    const base = tab === "cn" ? data.cn : data.shortObs;
    if (tab === "cn" || filter === "all") return base;
    return base.filter((r) => r.market === filter);
  }, [tab, filter, data.cn, data.shortObs]);

  const signalKey = (market: string, symbol: string) => market + ":" + symbol;

  useEffect(() => {
    const controller = new AbortController();
    setSignalLoading(true);
    setSignalError("");
    const items = rows.map((r) => ({ market: r.book || r.market, symbol: r.symbol }));
    fetch("/api/v1/watchlist/signals", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal: controller.signal,
      body: JSON.stringify({
        items,
        entry: data.entry,
        sell: data.sell,
      }),
    })
      .then(async (res) => {
        if (!res.ok) throw new Error(await res.text());
        return res.json() as Promise<{
          rule: { direction_note?: string; not_batch_rule?: string; combo_label?: string; rule_label?: string };
          items: SignalRow[];
        }>;
      })
      .then((payload) => {
        const map: Record<string, SignalRow> = {};
        for (const item of payload.items ?? []) {
          map[signalKey(item.market, item.symbol)] = item;
        }
        setSignals(map);
        const rule = payload.rule;
        setSignalRuleNote(
          [rule?.combo_label, rule?.rule_label, rule?.direction_note, rule?.not_batch_rule]
            .filter(Boolean)
            .join(" "),
        );
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setSignalError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setSignalLoading(false);
      });
    return () => controller.abort();
  }, [rows, data.entry, data.sell]);

  return (
    <section className="obs-watchlist" aria-label="观察股单">
      <header className="obs-watchlist-head">
        <div>
          <strong>观察股单</strong>
          <span className="hint">{data.comboLabel} · {data.ruleLabel}</span>
          <span className="hint">{data.distanceNote}</span>
          <span className="hint warn">{data.disclaimer}</span>
          <span className="hint">
            当日建议按股单标注全仓规则计算；信号日=该标的最新已有日线，并写在依据列。
            {signalLoading ? " 建议计算中…" : ""}
          </span>
          {signalRuleNote ? <span className="hint">{signalRuleNote}</span> : null}
          {signalError ? (
            <span className="hint warn" role="alert">
              建议接口失败：{signalError}
            </span>
          ) : null}
        </div>
        <div className="obs-watchlist-tabs" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={tab === "cn"}
            className={tab === "cn" ? "active" : ""}
            onClick={() => setTab("cn")}
          >
            {"A股确认段超额>0（" + data.cn.length + "）"}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "short"}
            className={tab === "short" ? "active" : ""}
            onClick={() => setTab("short")}
          >
            {"短样本检验段观察（" + data.shortObs.length + "）"}
          </button>
        </div>
      </header>
      {tab === "short" ? (
        <div className="obs-watchlist-filters">
          {(
            [
              ["all", "全部"],
              ["us", "美股"],
              ["hk", "港股"],
              ["cn", "A股"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              className={filter === id ? "active" : ""}
              onClick={() => setFilter(id)}
            >
              {label}
            </button>
          ))}
          <span className="hint">检验段超额&gt;0，不是事先选出的样本</span>
        </div>
      ) : (
        <p className="hint">
          入选只用确认段超额&gt;0；检验段超额一并列出供对照。点击切换到对应账本行情图，不接入下单。
        </p>
      )}
      <div className="obs-watchlist-table-wrap">
        <table className="obs-watchlist-table">
          <thead>
            <tr>
              <th>代码</th>
              <th>名称</th>
              <th>市场/账本</th>
              <th>确认收益</th>
              <th>确认超额</th>
              <th>检验收益</th>
              <th>检验超额</th>
              <th>当日建议</th>
              <th>策略依据</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r: WatchlistRow) => {
              const active =
                r.symbol === currentSymbol &&
                (r.book === currentMarket || r.market === currentMarket);
              const sig =
                signals[signalKey(r.book || r.market, r.symbol)] ||
                signals[signalKey(r.market, r.symbol)];
              const actionClass =
                sig?.action === "buy" ? "sig-buy" : sig?.action === "sell" ? "sig-sell" : "sig-none";
              return (
                <tr key={r.source + ":" + r.symbol} className={active ? "active" : ""}>
                  <td>
                    <button
                      type="button"
                      className="linkish"
                      disabled={disabled}
                      onClick={() => onOpen(r.book, r.symbol)}
                      title={"打开 " + r.symbol + "（" + marketUi(r.book).label + "）"}
                    >
                      {r.symbol}
                    </button>
                  </td>
                  <td>{r.name && r.name !== r.symbol ? r.name : "—"}</td>
                  <td>{marketUi(r.book).label}</td>
                  <td className={tone(r.confirmRet)}>{pct(r.confirmRet)}</td>
                  <td className={tone(r.confirmExcess)}>{pct(r.confirmExcess)}</td>
                  <td className={tone(r.holdoutRet)}>{pct(r.holdoutRet)}</td>
                  <td className={tone(r.holdoutExcess)}>{pct(r.holdoutExcess)}</td>
                  <td className={actionClass}>
                    {sig
                      ? (sig.action_label || "无建议") + (sig.asof ? " · " + sig.asof : "")
                      : signalLoading
                        ? "…"
                        : "—"}
                  </td>
                  <td className="sig-basis" title={sig?.basis || ""}>
                    {sig?.basis || (signalLoading ? "计算中…" : signalError ? "接口失败" : "—")}
                  </td>
                </tr>
              );
            })}
            {rows.length === 0 ? (
              <tr>
                <td colSpan={9}>暂无标的</td>
              </tr>
            ) : null}
          </tbody>
        </table>
      </div>
    </section>
  );
}
