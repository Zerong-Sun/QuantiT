"""T+1 share-change flow, dual thresholds, sync filter and cooldown.

The decision order matches the upstream end-of-day classifier: a synchronized
large subscription outranks a synchronized reduction, which outranks routine
rotation. Z-scores use the previous window only, so the current day is not in
its own mean or standard deviation.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np
import pandas as pd

from quantit.cn_etf_flow.catalog import (
    BEHAVIOR_ACCUMULATION,
    BEHAVIOR_DEFENSE,
    BEHAVIOR_LABELS,
    BEHAVIOR_NORMAL,
    BEHAVIOR_REDUCTION,
    BEHAVIOR_ROTATION,
    ETF_MAP,
    THRESHOLDS,
)


def behavior_label(code: str) -> str:
    return BEHAVIOR_LABELS[code]


def _num(row: Mapping, key: str, default: float = 0.0) -> float:
    value = row.get(key)
    if value is None:
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if np.isnan(number):
        return default
    return number


def is_major_buy(row: Mapping, thresholds=THRESHOLDS) -> bool:
    flow = _num(row, "total_flow_yi")
    score = _num(row, "flow_zscore")
    magnitude = (
        (flow >= thresholds.buy_min_flow_yi and score >= thresholds.buy_min_zscore)
        or (flow >= thresholds.buy_super_flow_yi and score >= thresholds.buy_super_zscore)
    )
    synced = (
        int(_num(row, "buy_mgr_cnt")) >= thresholds.min_sync_managers
        or int(_num(row, "buy_etf_cnt")) >= thresholds.min_sync_etfs
    )
    return bool(magnitude and synced)


def is_major_sell(row: Mapping, thresholds=THRESHOLDS) -> bool:
    flow = _num(row, "total_flow_yi")
    score = _num(row, "flow_zscore")
    magnitude = (
        (flow <= thresholds.sell_max_flow_yi and score <= thresholds.sell_max_zscore)
        or (flow <= thresholds.sell_super_flow_yi and score <= thresholds.sell_super_zscore)
    )
    synced = (
        int(_num(row, "sell_mgr_cnt")) >= thresholds.min_sync_managers
        or int(_num(row, "sell_etf_cnt")) >= thresholds.min_sync_etfs
    )
    high_level = _num(row, "hs300_ret1") >= 0.0 or _num(row, "hs300_ret20") > 0.0
    return bool(magnitude and synced and high_level)


def is_rotation(row: Mapping, thresholds=THRESHOLDS) -> bool:
    flow = _num(row, "total_flow_yi")
    divergent = (
        _num(row, "max_buy_yi") >= thresholds.rotation_divergence_yi
        and _num(row, "max_sell_yi") <= -thresholds.rotation_divergence_yi
    )
    return bool(abs(flow) >= thresholds.rotation_min_abs_yi or divergent)


def classify_day(row: Mapping, thresholds=THRESHOLDS) -> str:
    """Mutually exclusive behavior code for one trading day."""
    if is_major_buy(row, thresholds):
        return BEHAVIOR_DEFENSE if _num(row, "hs300_ret1") < 0.0 else BEHAVIOR_ACCUMULATION
    if is_major_sell(row, thresholds):
        return BEHAVIOR_REDUCTION
    if is_rotation(row, thresholds):
        return BEHAVIOR_ROTATION
    return BEHAVIOR_NORMAL


def rolling_zscore(values: Sequence[float], window: int | None = None, min_periods: int | None = None) -> list[float]:
    """Population of prior days only. A zero or short window becomes 0, not a fabricated extreme."""
    window = THRESHOLDS.zscore_window if window is None else window
    min_periods = THRESHOLDS.zscore_min_periods if min_periods is None else min_periods
    series = pd.Series(list(values), dtype=float)
    prior = series.shift(1)
    mean = prior.rolling(window, min_periods=min_periods).mean()
    std = prior.rolling(window, min_periods=min_periods).std().replace(0, np.nan)
    return ((series - mean) / std).fillna(0.0).tolist()


def dedupe_events(dates: Sequence[str], calendar: Sequence[str], cooldown: int | None = None) -> list[str]:
    """Keep an event only when more than `cooldown` trading days separate it from the previous kept event."""
    cooldown = THRESHOLDS.cooldown_days if cooldown is None else cooldown
    position = {day: index for index, day in enumerate(calendar)}
    selected: list[str] = []
    last = -10**9
    for day in sorted(dates):
        index = position.get(day)
        if index is None:
            continue
        if index - last > cooldown:
            selected.append(day)
            last = index
    return selected


def annotate_cooldown(days: list[dict], cooldown: int | None = None) -> list[dict]:
    ordered = sorted(days, key=lambda row: row["trade_date"])
    calendar = [row["trade_date"] for row in ordered]
    flagged = [row["trade_date"] for row in ordered if row["behavior_code"] != BEHAVIOR_NORMAL]
    kept = set(dedupe_events(flagged, calendar, cooldown))
    annotated = []
    for row in ordered:
        event = row["behavior_code"] != BEHAVIOR_NORMAL
        annotated.append({
            **row,
            "event_kept": bool(event and row["trade_date"] in kept),
            "cooldown_active": bool(event and row["trade_date"] not in kept),
        })
    return annotated


def _prepare(frame: pd.DataFrame, columns: tuple[str, ...]) -> pd.DataFrame:
    out = frame.copy()
    missing = [name for name in columns if name not in out.columns]
    if missing:
        raise ValueError("missing columns: " + ", ".join(missing))
    out["code"] = out["code"].astype(str).str.replace(r"\D", "", regex=True).str.zfill(6)
    out["date"] = out["date"].map(_as_date)
    out = out[out["code"].isin(ETF_MAP)]
    out = out.dropna(subset=["date"]).drop_duplicates(["date", "code"], keep="last")
    return out


def _as_date(value) -> str | None:
    text = str(value).strip()
    if not text or text.lower() == "nan":
        return None
    if len(text) >= 8 and text[:8].isdigit() and (len(text) == 8 or not text[4].isdigit()):
        if len(text) == 8 and text.isdigit():
            return f"{text[:4]}-{text[4:6]}-{text[6:8]}"
    return text[:10]


def build_panel(
    shares: pd.DataFrame,
    prices: pd.DataFrame,
    index_bars: pd.DataFrame,
) -> tuple[list[dict], list[dict], list[dict]]:
    """Return daily summaries, per-ETF flows and share-split adjustments.

    A calendar gap above 10 days, a missing prior close, or a detected split/merge
    contributes zero flow. Those rows are not filled with an estimated subscription.
    """
    if shares.empty or prices.empty:
        return [], [], []
    left = _prepare(shares, ("date", "code", "shares"))
    right = _prepare(prices, ("date", "code", "close", "amount"))
    left["shares"] = pd.to_numeric(left["shares"], errors="coerce")
    right["close"] = pd.to_numeric(right["close"], errors="coerce")
    right["amount"] = pd.to_numeric(right["amount"], errors="coerce").fillna(0.0)
    merged = left.merge(right[["date", "code", "close", "amount"]], on=["date", "code"], how="inner")
    merged = merged.dropna(subset=["shares", "close"]).sort_values(["code", "date"]).reset_index(drop=True)
    if merged.empty:
        return [], [], []

    merged["dt"] = pd.to_datetime(merged["date"])
    grouped = merged.groupby("code", sort=False)
    merged["prev_dt"] = grouped["dt"].shift(1)
    merged["prev_shares"] = grouped["shares"].shift(1)
    merged["prev_close"] = grouped["close"].shift(1)
    gap = (merged["dt"] - merged["prev_dt"]).dt.days
    valid = merged["prev_shares"].gt(0) & merged["prev_close"].gt(0) & gap.notna() & (gap <= THRESHOLDS.share_gap_days)
    raw_flow = (merged["shares"] - merged["prev_shares"]) * merged["close"]
    merged["flow_yi"] = 0.0
    merged.loc[valid, "flow_yi"] = (raw_flow[valid] / 1e8).astype(float)
    share_ratio = merged["shares"] / merged["prev_shares"]
    price_ratio = merged["close"] / merged["prev_close"]
    extreme = (share_ratio < 0.65) | (share_ratio > 1.60)
    amount_clause = raw_flow.abs().gt(1.5 * merged["amount"]) & merged["flow_yi"].abs().gt(25.0)
    price_clause = (share_ratio * price_ratio - 1.0).abs().lt(0.15)
    is_split = (valid & extreme & (amount_clause | price_clause)).fillna(False)

    adjustments = []
    for row in merged.loc[is_split].itertuples(index=False):
        meta = ETF_MAP[row.code]
        adjustments.append({
            "date": row.date,
            "code": row.code,
            "name": meta["name"],
            "share_ratio": round(float(row.shares / row.prev_shares), 4),
            "price_ratio": round(float(row.close / row.prev_close), 4),
            "raw_flow_yi": round(float(row.flow_yi), 4),
        })
    merged.loc[is_split, "flow_yi"] = 0.0
    merged["manager"] = merged["code"].map(lambda code: ETF_MAP[code]["manager"])
    merged["name"] = merged["code"].map(lambda code: ETF_MAP[code]["name"])
    merged["index_group"] = merged["code"].map(lambda code: ETF_MAP[code]["index_group"])
    gate = THRESHOLDS.single_etf_sync_yi
    merged["buy_sync"] = merged["flow_yi"] >= gate
    merged["sell_sync"] = merged["flow_yi"] <= -gate

    days: list[dict] = []
    for trade_date, part in merged.groupby("date", sort=True):
        buy = part.loc[part["buy_sync"]]
        sell = part.loc[part["sell_sync"]]
        days.append({
            "trade_date": str(trade_date),
            "total_flow_yi": float(part["flow_yi"].sum()),
            "core_amount_yi": float(part["amount"].sum() / 1e8),
            "etf_count": int(len(part)),
            "buy_etf_cnt": int(part["buy_sync"].sum()),
            "sell_etf_cnt": int(part["sell_sync"].sum()),
            "buy_mgr_cnt": int(buy["manager"].nunique()) if not buy.empty else 0,
            "sell_mgr_cnt": int(sell["manager"].nunique()) if not sell.empty else 0,
            "max_buy_yi": float(part["flow_yi"].max()),
            "max_sell_yi": float(part["flow_yi"].min()),
        })

    index = index_bars.copy()
    index["date"] = index["date"].map(_as_date)
    index["close"] = pd.to_numeric(index["close"], errors="coerce")
    index = index.dropna(subset=["date", "close"]).drop_duplicates("date", keep="last").sort_values("date")
    index["hs300_ret1"] = index["close"].pct_change() * 100.0
    index["hs300_ret20"] = index["close"].pct_change(20) * 100.0
    returns = index.set_index("date")[["hs300_ret1", "hs300_ret20"]]
    for row in days:
        ret = returns.loc[row["trade_date"]] if row["trade_date"] in returns.index else None
        row["hs300_ret1"] = None if ret is None or pd.isna(ret["hs300_ret1"]) else float(ret["hs300_ret1"])
        row["hs300_ret20"] = None if ret is None or pd.isna(ret["hs300_ret20"]) else float(ret["hs300_ret20"])

    scores = rolling_zscore([row["total_flow_yi"] for row in days])
    for row, score in zip(days, scores):
        row["flow_zscore"] = float(score)
        code = classify_day(row)
        row["behavior_code"] = code
        row["behavior"] = behavior_label(code)

    flows = []
    for row in merged.itertuples(index=False):
        if row.buy_sync:
            side = "buy"
        elif row.sell_sync:
            side = "sell"
        else:
            side = "none"
        flows.append({
            "trade_date": row.date,
            "code": row.code,
            "name": row.name,
            "manager": row.manager,
            "index_group": row.index_group,
            "flow_yi": float(row.flow_yi),
            "close": float(row.close),
            "shares": float(row.shares),
            "amount_yi": float(row.amount) / 1e8,
            "sync_flag": bool(row.buy_sync or row.sell_sync),
            "sync_side": side,
        })
    return annotate_cooldown(days), flows, adjustments
