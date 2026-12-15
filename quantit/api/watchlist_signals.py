"""Daily watch signals, versioned SQLite snapshots and background scans."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import sqlite3
from contextlib import closing
from functools import lru_cache
from tempfile import NamedTemporaryFile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, List, Optional

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from quantit.analysis.trendlines import polynomial_regression, savitzky_golay, ema, sma
from quantit.paper.books import venue_of

RULE_ID = "poly60_sg41_full_position_v1"
Method = str
METHODS = {
    "poly": (RULE_ID, "多项式 60", "因果 SG 41"),
    "short": ("poly40_sg21_v1", "多项式 40/阶2", "因果 SG 21/阶3"),
    "ema": ("ema_8_30_v1", "EMA 30", "EMA 8"),
    "sma": ("sma_50_200_v1", "SMA 200", "SMA 50"),
}
# A is the reference line. B minus A, divided by the close, drives the signal.
PRESETS = {
    "poly": "pair_polyreg_60_2_savgol_41_2",
    "short": "pair_polyreg_40_2_savgol_21_3",
    "ema": "pair_ema_30_0_ema_8_0",
    "sma": "pair_sma_200_0_sma_50_0",
}


def pair_spec(method):
    encoded = PRESETS.get(method, method)
    line = r"(polyreg|savgol|ema|sma)_([1-9][0-9]{0,2})_([0-5])"
    match = re.fullmatch("pair_" + line + "_" + line, encoded)
    if not match:
        raise HTTPException(422, "无效的趋势线组合")
    parts = match.groups()
    lines = []
    for offset in (0, 3):
        kind, window, degree = parts[offset:offset+3]
        w, d = int(window), int(degree)
        if kind in ("sma", "ema"):
            valid = 2 <= w <= 250 and d == 0
            label = f"{kind.upper()} {w}"
        else:
            valid = 1 <= d < w and (8 <= w <= 200 if kind == "polyreg" else 5 <= w <= 101 and w % 2 == 1)
            label = ("多项式" if kind == "polyreg" else "因果 SG") + f" {w}/阶{d}"
        if not valid:
            raise HTTPException(422, "窗口或阶数不合法，因果 SG 必须为奇数窗口")
        lines.append((kind, w, d, label))
    if lines[0] == lines[1] or (lines[0][2] and lines[0][1:3] == lines[1][1:3]):
        raise HTTPException(422, "两条线计算结果相同，请调整窗口或阶数")
    return lines


def evaluate_line(close, spec):
    kind, window, degree, _ = spec
    if kind == "polyreg":
        return polynomial_regression(close, window, degree)
    if kind == "savgol":
        return savitzky_golay(close, window, degree, causal=True)
    return (ema if kind == "ema" else sma)(close, window)


DEFAULT_ENTRY = 0.015
DEFAULT_SELL = 0.05
CACHE_DIR = Path.home() / ".quantit" / "cache" / "watchlist_signals"
CACHE_TTL_SEC = 30 * 60


class WatchItem(BaseModel):
    market: str
    symbol: str


class WatchSignalsIn(BaseModel):
    items: List[WatchItem] = Field(default_factory=list)
    entry: float = Field(DEFAULT_ENTRY, gt=0, allow_inf_nan=False)
    sell: float = Field(DEFAULT_SELL, gt=0, allow_inf_nan=False)


def _rule_meta(entry: float, sell: float) -> dict[str, Any]:
    return {
        "id": RULE_ID,
        "combo_label": "多项式 60/阶2 + 因果 SG 41/阶2",
        "rule_label": "低点买入、高点卖出（交叉不平仓）",
        "entry": entry,
        "sell": sell,
        "entry_label": f"{entry * 100:.2f}%",
        "sell_label": f"{sell * 100:.2f}%",
        "gap_definition": "gap = (因果SG − 多项式) / 收盘价",
        "direction_note": (
            "观察股单标注的全仓规则：多项式相对更低（因果 SG 更高）且 gap≥入场距离时买入；"
            "因果 SG 相对更低且 gap≤−卖出距离时卖出；交叉本身不平仓。"
            "信号看最新已有日线收盘，下一开盘才成交。"
        ),
        "not_batch_rule": (
            "不含后来讨论的分批规则（因果更低时买入、分段卖出）；"
            "股单筛选与当日建议均按本条全仓规则。"
        ),
    }


def _cache_key(market: str, symbol: str, entry: float, sell: float, asof: str) -> str:
    def precise(value):
        rounded = f"{value:.6f}"
        return rounded if float(rounded) == value else repr(value)
    return f"{market}|{symbol}|{precise(entry)}|{precise(sell)}|{asof}"


def _cache_path(key: str) -> Path:
    safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in key)
    return CACHE_DIR / f"{safe}.json"


def _read_cache(key: str) -> dict[str, Any] | None:
    path = _cache_path(key)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        age = time.time() - float(payload["_cached_at"])
        row = payload["data"]
        if not 0 <= age <= CACHE_TTL_SEC or not isinstance(row, dict):
            return None
        if row.get("rule_id") != RULE_ID or not isinstance(row.get("asof"), str):
            return None
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", row["asof"]):
            return None
        return row
    except (OSError, TypeError, ValueError, KeyError):
        return None


def _write_cache(key: str, data: dict[str, Any]) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=CACHE_DIR, delete=False, encoding="utf-8") as tmp:
        json.dump({"_cached_at": time.time(), "data": data}, tmp, ensure_ascii=False, allow_nan=False)
    os.replace(tmp.name, _cache_path(key))


def _bar_date(index_value) -> str:
    return pd.Timestamp(index_value).strftime("%Y-%m-%d")


def _load_cached_bars(symbol: str) -> tuple[pd.DataFrame | None, str]:
    """Fall back to ~/.quantit/cache/{symbol}_1d.parquet when live fetch fails."""
    from quantit.utils.config import get_config

    path = get_config().cache_dir / f"{symbol}_1d.parquet"
    if not path.is_file():
        return None, f"本地缓存不存在：{path.name}"
    try:
        df = pd.read_parquet(path)
    except Exception as exc:  # noqa: BLE001
        return None, f"本地缓存读取失败：{type(exc).__name__}"
    if df is None or df.empty or "close" not in df.columns:
        return None, f"本地缓存为空或缺 close：{path.name}"
    df = df.copy()
    df.index = pd.to_datetime(df.index).tz_localize(None)
    return df, f"本地缓存 {path.name}"


MIN_WINDOW = 60
HISTORY_ROOT = Path.home() / ".quantit" / "history"
_AK_US_CACHE: dict[str, tuple[float, pd.DataFrame]] = {}
_AK_US_TTL_SEC = 30 * 60
_AK_US_LOCK = threading.Lock()


def _normalize_bars(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    if not isinstance(df.index, pd.DatetimeIndex):
        if "date" in df.columns:
            df.index = pd.to_datetime(df["date"])
        else:
            df.index = pd.to_datetime(df.index)
    if getattr(df.index, "tz", None) is not None:
        df.index = df.index.tz_localize(None)
    df.index = pd.DatetimeIndex(df.index).normalize()
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df


def _valid_close_count(df: pd.DataFrame | None) -> int:
    if df is None or df.empty or "close" not in df.columns:
        return 0
    return int(pd.to_numeric(df["close"], errors="coerce").notna().sum())


def _last_day(df: pd.DataFrame | None) -> pd.Timestamp | None:
    if df is None or df.empty:
        return None
    close = pd.to_numeric(df["close"], errors="coerce").dropna() if "close" in df.columns else df.iloc[:, 0]
    if close.empty:
        return None
    return pd.Timestamp(close.index[-1]).normalize()


def _drop_unfinished(adapter, df: pd.DataFrame) -> pd.DataFrame:
    """Same rule as MarketAdapter.fetch_bars: daily signals skip an unfinished session."""
    from datetime import datetime, time as dtime, timedelta
    from zoneinfo import ZoneInfo

    if df is None or df.empty:
        return df
    local = datetime.now(ZoneInfo(adapter.timezone))
    close_hour = 15 if adapter.market_id in {"cn", "cl"} else 16
    cutoff = local.date() if local.time() >= dtime(close_hour, 5) else local.date() - timedelta(days=1)
    return df.loc[df.index <= pd.Timestamp(cutoff)]


def _load_history_bars(symbol: str):
    if not re.fullmatch(r"[A-Za-z0-9.^=_-]+", symbol):
        return None, "代码格式错误"
    return _history_snapshot(symbol, int(time.time() // 1800))


@lru_cache(maxsize=256)
def _history_snapshot(symbol: str, epoch: int) -> tuple[pd.DataFrame | None, str]:
    """Newest local history feed for this symbol under ~/.quantit/history (read-only)."""
    if not HISTORY_ROOT.is_dir():
        return None, "本地历史目录不存在"
    best: tuple[pd.Timestamp, int, pd.DataFrame, Path] | None = None
    for path in sorted(HISTORY_ROOT.glob(f"*/feeds/*/{symbol}.parquet"), reverse=True)[:3]:
        try:
            df = _normalize_bars(pd.read_parquet(path))
        except Exception:  # noqa: BLE001
            continue
        last = _last_day(df)
        if last is None:
            continue
        n = _valid_close_count(df)
        if best is None or (last, n) > (best[0], best[1]):
            best = (last, n, df, path)
    if best is None:
        return None, f"本地历史无 {symbol}"
    rel = best[3].relative_to(HISTORY_ROOT)
    return best[2], f"本地历史 {rel}"


def _load_akshare_us_daily(symbol: str) -> tuple[pd.DataFrame | None, str]:
    """US daily bars from akshare.stock_us_daily, kept in memory only."""
    now = time.time()
    with _AK_US_LOCK:
        hit = _AK_US_CACHE.get(symbol)
        if hit and now - hit[0] < _AK_US_TTL_SEC:
            return hit[1].copy(), "akshare.stock_us_daily"
    try:
        import akshare as ak

        raw = ak.stock_us_daily(symbol=symbol, adjust="qfq")
    except Exception as exc:  # noqa: BLE001
        return None, f"akshare.stock_us_daily 失败：{type(exc).__name__}"
    if raw is None or raw.empty or "close" not in raw.columns:
        return None, "akshare.stock_us_daily 无数据"
    df = _normalize_bars(raw)
    with _AK_US_LOCK:
        _AK_US_CACHE[symbol] = (now, df)
    return df.copy(), "akshare.stock_us_daily"


def saved_bars(adapter, canonical):
    """Share a single adjusted fallback between the daily chart and its overlays."""
    from quantit.data.daily_store import clean
    from quantit.paper.history_data import adjusted

    if not re.fullmatch(r"[A-Za-z0-9.^=_-]+", canonical):
        return None, ""
    venue = adapter.market_id
    store = getattr(getattr(adapter, "provider", None), "store", None)
    if store is not None:
        frame = store.read(venue, canonical)
        if frame is not None:
            return frame, frame.attrs["source"] + " · " + frame.attrs["basis"]
    for load in (_load_history_bars, _load_cached_bars):
        frame, source = load(canonical)
        if frame is not None:
            try:
                return clean(adjusted(frame), venue), source
            except (ValueError, KeyError):
                continue
    return None, ""


def _choose_bars(adapter, venue: str, canonical: str, live_df, live_error):
    """Pick bars for the signal.

    Live bars win when they cover the indicator window and are not clearly older
    than another readable source. Otherwise use the readable source with the
    newest last bar (ties: local history before akshare before
    the short quote cache). Nothing is written back to the quote cache.
    """
    notes: list[str] = []
    live_ok = live_df is not None and not live_df.empty
    if live_ok:
        live_df = _normalize_bars(live_df)
    live_n = _valid_close_count(live_df) if live_ok else 0
    live_last = _last_day(live_df) if live_ok else None

    if live_ok and live_n >= MIN_WINDOW and live_last is not None:
        if live_df.attrs.get("source"):
            return live_df, live_df.attrs["source"] + " · " + live_df.attrs["basis"], notes
        from datetime import datetime
        from zoneinfo import ZoneInfo

        today = pd.Timestamp(datetime.now(ZoneInfo(adapter.timezone)).date())
        if live_last == today:
            return live_df, "live", notes

    candidates: list[tuple[pd.Timestamp, int, int, pd.DataFrame, str]] = []
    if live_ok and live_last is not None:
        candidates.append((live_last, live_n, 3, live_df, "live"))
    store = getattr(getattr(adapter, "provider", None), "store", None)
    if store is not None:
        stored = store.read(venue, canonical, minimum=MIN_WINDOW)
        if stored is not None:
            label = stored.attrs["source"] + " · " + stored.attrs["basis"]
            candidates.append((stored.index[-1], len(stored), 4, stored, label))
    cached, cached_label = _load_cached_bars(canonical)
    if cached is not None:
        cached = _drop_unfinished(adapter, _normalize_bars(cached))
        last = _last_day(cached)
        if last is not None:
            candidates.append((last, _valid_close_count(cached), 0, cached, cached_label))
    hist, hist_label = _load_history_bars(canonical)
    if hist is not None:
        from quantit.paper.history_data import adjusted
        hist = _drop_unfinished(adapter, adjusted(hist))
        last = _last_day(hist)
        if last is not None:
            candidates.append((last, _valid_close_count(hist), 2, hist, hist_label))
    if venue == "us" and not (live_ok and live_n >= MIN_WINDOW):
        ak_df, ak_label = _load_akshare_us_daily(canonical)
        if ak_df is not None:
            ak_df = _drop_unfinished(adapter, ak_df)
            last = _last_day(ak_df)
            if last is not None:
                candidates.append((last, _valid_close_count(ak_df), 1, ak_df, ak_label))
        elif ak_label:
            notes.append(ak_label)

    if live_error is not None:
        notes.append(f"实时拉取失败：{type(live_error).__name__}")

    if not candidates:
        return None, "无可用日线", notes

    newest = max(c[0] for c in candidates)
    if (
        live_ok
        and live_n >= MIN_WINDOW
        and live_last is not None
        and newest == live_last
    ):
        return live_df, "live", notes

    adequate = [c for c in candidates if c[1] >= MIN_WINDOW]
    pool = adequate or candidates
    pool.sort(key=lambda c: (c[0], c[2], c[1]), reverse=True)
    chosen = pool[0]
    if live_ok and chosen[4] != "live":
        if live_n < MIN_WINDOW:
            notes.append(f"实时日线仅 {live_n} 根，不足 {MIN_WINDOW} 根窗口")
        elif live_last is not None and chosen[0] > live_last:
            notes.append(f"实时日线最后一天 {live_last.date()} 早于 {chosen[0].date()}")
    return chosen[3], chosen[4], notes



def signal_db():
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(CACHE_DIR / "signals.sqlite3", timeout=15)
    db.execute("""CREATE TABLE IF NOT EXISTS signals(
        method TEXT, market TEXT, symbol TEXT, day TEXT, stamp TEXT, payload TEXT,
        PRIMARY KEY(method, market, symbol, day)) WITHOUT ROWID""")
    return db


def save_signal(method, row, stamp):
    with closing(signal_db()) as db, db:
        db.execute("INSERT OR REPLACE INTO signals VALUES(?,?,?,?,?,?)",
                   (method, row["market"], row["symbol"], row["asof"], stamp,
                    json.dumps(row, ensure_ascii=False, allow_nan=False)))


def source_versions(store):
    if store is None:
        return {}
    with closing(store.connect()) as db:
        rows = db.execute("""SELECT venue,symbol,source,last_day,updated,n FROM coverage
                             ORDER BY last_day,n""")
        return {(v, s): (day, json.dumps([src, day, updated, n]))
                for v,s,src,day,updated,n in rows if n >= MIN_WINDOW}


def compute_one(registry, market: str, symbol: str, entry: float, sell: float, *, refresh=False, chart=False, method: Method="poly", stamp=None) -> dict[str, Any]:
    a, b = pair_spec(method)
    rule_id, slow, fast = METHODS.get(method, (method, a[3], b[3]))
    rule = _rule_meta(entry, sell)
    if method != "poly":
        rule["combo_label"] = fast + " / " + slow
    base: dict[str, Any] = {
        "market": market,
        "symbol": symbol,
        "rule_id": rule_id,
        "asof": None,
        "action": "none",
        "action_label": "无建议",
        "gap": None,
        "gap_label": None,
        "poly": None,
        "sg": None,
        "close": None,
        "basis": "",
        "error": None,
        "bars_source": None,
    }
    try:
        adapter = registry.get(venue_of(market))
        canonical = adapter.normalize_symbol(symbol)
        base["symbol"] = canonical
        if not re.fullmatch(r"[A-Za-z0-9.^=_-]{1,64}", canonical):
            raise ValueError("代码格式错误")
        latest = _cache_key(market, canonical, entry, sell, "latest")
        if not refresh and not chart and method == "poly":
            hit = _read_cache(latest)
            if hit and hit.get("symbol") == canonical and hit.get("market") == market:
                from quantit.data.daily_store import cutoff
                return dict(hit, cached=True, stale=hit["asof"] < str(cutoff(venue_of(market)).date()))
        end_ts = pd.Timestamp.utcnow()
        start_ts = end_ts - pd.Timedelta(days=365 * 4)
        live_df: pd.DataFrame | None = None
        live_error: Exception | None = None
        try:
            live_df = adapter.fetch_bars(canonical, "1d", start_ts, end_ts)
        except Exception as exc:  # noqa: BLE001
            live_error = exc
        df, bars_source, source_notes = _choose_bars(
            adapter, venue_of(market), canonical, live_df, live_error
        )
        if df is None or df.empty:
            base["error"] = "无日线"
            base["basis"] = (
                f"规则：{rule['combo_label']}，{rule['rule_label']}；"
                f"入场 {rule['entry_label']} / 卖出 {rule['sell_label']}。"
                "实时日线与本地历史、缓存都不可用，无法计算当日建议。"
                + (" " + "；".join(source_notes) if source_notes else "")
            )
            return base
        base["bars_source"] = bars_source
        close = df["close"].astype(float)
        poly, sg = evaluate_line(close, a), evaluate_line(close, b)
        if len(close) < max(a[1], b[1]):
            base["error"] = "指标不足"
            base["asof"] = _bar_date(df.index[-1])
            return base
        gap = (sg - poly) / close.where(close > 0)
        valid = gap.replace([float("inf"), -float("inf")], float("nan")).dropna()
        if valid.empty or valid.index[-1] != df.index[-1]:
            base["error"] = "指标不足"
            base["asof"] = _bar_date(df.index[-1])
            base["basis"] = (
                f"规则：{rule['combo_label']}，{rule['rule_label']}；"
                f"入场 {rule['entry_label']} / 卖出 {rule['sell_label']}。"
                f"最新日线 {_bar_date(df.index[-1])}（来源 {bars_source}），但窗口不足，无法得到 gap。"
            )
            return base
        idx = valid.index[-1]
        gap_v = float(valid.iloc[-1])
        close_v = float(close.loc[idx])
        poly_v = float(poly.loc[idx])
        sg_v = float(sg.loc[idx])
        asof = _bar_date(idx)
        if gap_v >= entry:
            action, action_label = "buy", "买入"
            why = (
                f"信号日 {asof} 收盘 gap={gap_v*100:+.2f}% ≥ 入场 {entry*100:.2f}% "
                f"（{fast} {sg_v:.4f} 高于 {slow} {poly_v:.4f}）。"
                "按股单标注全仓规则给出买入建议；交叉本身不平仓；下一开盘才成交。"
            )
        elif gap_v <= -sell:
            action, action_label = "sell", "卖出"
            why = (
                f"信号日 {asof} 收盘 gap={gap_v*100:+.2f}% ≤ −卖出 {sell*100:.2f}% "
                f"（{fast} {sg_v:.4f} 低于 {slow} {poly_v:.4f}）。"
                "按股单标注全仓规则给出卖出建议；交叉本身不平仓；下一开盘才成交。"
            )
        else:
            action, action_label = "none", "无建议"
            why = (
                f"信号日 {asof} 收盘 gap={gap_v*100:+.2f}%，"
                f"未达买入阈值（≥{entry*100:.2f}%）也未达卖出阈值（≤−{sell*100:.2f}%），"
                "故无建议。交叉本身不平仓。"
            )
        source_note = f" 日线来源：{bars_source}。"
        if bars_source != "live":
            source_note += f" 这是已存日线截至 {asof} 的信号，不是当前可交易实时行情。"
        if source_notes:
            source_note += " " + "；".join(source_notes) + "。"
        lag_days = (pd.Timestamp.now(tz=adapter.timezone).tz_localize(None).normalize() - pd.Timestamp(asof)).days
        if lag_days > 5:
            source_note += f" 注意：信号日 {asof} 距今 {lag_days} 天，可能不是最近交易日。"
        out = {
            "market": market,
            "symbol": canonical,
            "rule_id": rule_id,
            "asof": asof,
            "action": action,
            "action_label": action_label,
            "gap": gap_v,
            "gap_label": f"{gap_v * 100:+.2f}%",
            "poly": poly_v,
            "sg": sg_v,
            "close": close_v,
            "bars_source": bars_source,
            "basis": (
                f"依据：{rule['combo_label']} · {rule['rule_label']}；"
                f"gap=({fast}−{slow})/close；入场 {rule['entry_label']} / 卖出 {rule['sell_label']}。"
                + why
                + source_note
                + " 非分批规则。"
            ),
            "error": None,
            "cached": False,
        }
        previous = float(gap.iloc[-2]) if len(gap) > 1 and math.isfinite(gap.iloc[-2]) else None
        prev = None if previous is None else "buy" if previous >= entry else "sell" if previous <= -sell else "none"
        from quantit.data.daily_store import cutoff
        out["stale"] = idx < cutoff(venue_of(market))
        out["previous"] = prev
        out["change"] = ("首条" if prev is None else "持续" if prev == action else
                         "退出" if action == "none" else "新增" if prev == "none" else "反转")
        if chart:
            bars = df.loc[:idx].tail(240)
            out["bars"] = [dict(time=_bar_date(day), **{k: float(row[k]) for k in ("open","high","low","close")},
                                volume=float(row.get("volume", 0)) if pd.notna(row.get("volume")) else 0)
                           for day, row in bars.dropna(subset=["open","high","low","close"]).iterrows()]
            out["series"] = [
                dict(id=key, label=label, color=color, points=[
                    dict(time=_bar_date(day), value=float(val)) for day, val in values.reindex(bars.index).dropna().items()])
                for key, label, color, values in [("polyreg" if method == "poly" else method+"_slow",slow,"#2563eb",poly),("savgol" if method == "poly" else method+"_fast",fast,"#c26b18",sg)]]
            return out
        if entry == DEFAULT_ENTRY and sell == DEFAULT_SELL:
            if df.attrs.get("updated") and df.attrs.get("source") and (not stamp or json.loads(stamp)[2] != df.attrs["updated"]):
                store = getattr(getattr(adapter, "provider", None), "store", None)
                if store is not None:
                    stamp = source_versions(store).get((venue_of(market), canonical), (None, None))[1]
            save_signal(method, out, stamp)
        if method == "poly":
            _write_cache(latest, out)
        return out
    except Exception as exc:
        base["error"] = f"{type(exc).__name__}: {exc}"
        base["basis"] = (
            f"规则：{rule['combo_label']}，{rule['rule_label']}；"
            f"入场 {rule['entry_label']} / 卖出 {rule['sell_label']}。"
            f"计算失败：{type(exc).__name__}。"
        )
        return base


def latest_snapshot(method="poly"):
    with closing(signal_db()) as db:
        records = db.execute("""SELECT payload,stamp FROM signals JOIN (
            SELECT market,symbol,max(day) day FROM signals WHERE method=? GROUP BY market,symbol
            ) USING(market,symbol,day) WHERE method=?""", (method,method)).fetchall()
    return [dict(json.loads(raw), stamp=stamp) for raw,stamp in records]


class WatchScanner:
    """Single background worker. Never places orders or changes account selection."""
    def __init__(self, registry, method="poly", store=None):
        self.positions = None
        self.workers = [self]
        self.method = method
        self.store = store
        self.skipped = 0
        self.registry = registry
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.running = False
        self.errors = {}
        self.done = 0
        self.universe = json.loads(Path(__file__).with_name("watch_universe.json").read_text())
        self.batch_size = len(self.universe)

    def start(self, failed_only=False, allowed=None):
        with self.lock:
            if self.running:
                return
            from quantit.data.daily_store import cutoff
            versions = source_versions(self.store)
            ready = {(r["market"],r["symbol"]) for r in latest_snapshot(self.method)
                     if r["stamp"] and r["asof"] >= str(cutoff(r["market"]).date())
                     and versions.get((r["market"],r["symbol"])) == (r["asof"],r["stamp"])}
            requested = [x for x in self.universe if (allowed is None or tuple(x) in allowed)
                         and (not failed_only or x[1] in self.errors)]
            items = [x for x in requested if tuple(x) not in ready or x[1] in self.errors]
            self.skipped = len(requested) - len(items)
            self.done = 0
            self.batch_size = len(items)
            if not items:
                return
            self.running = True
        def scan():
            try:
                for market, symbol in items:
                    if self.stop.is_set():
                        break
                    try:
                        row = compute_one(self.registry, market, symbol, DEFAULT_ENTRY, DEFAULT_SELL, refresh=True,
                                          method=self.method, stamp=versions.get((market,symbol),(None,None))[1])
                    except Exception as exc:
                        row = {"error": type(exc).__name__}
                    with self.lock:
                        if row.get("error"):
                            self.errors[symbol] = row["error"]
                        else:
                            self.errors.pop(symbol, None)
                        self.done += 1
            finally:
                with self.lock:
                    self.running = False
        threading.Thread(target=scan, daemon=True, name="watchlist-refresh").start()

    def warm_baskets(self):
        from quantit.markets.assets import asset_class
        from quantit.paper.recovery import BOOK_SYMBOLS
        seen = {tuple(pair) for pair in self.universe}
        baskets = {book: list(symbols) for book, symbols in BOOK_SYMBOLS.items()}
        if self.positions:
            for pos in self.positions():
                if venue_of(pos.market_id) in {"us", "hk", "cn"}:
                    baskets.setdefault(pos.market_id, []).append(pos.symbol)
        for book, symbols in baskets.items():
            venue = venue_of(book)
            for symbol in symbols:
                if (venue, symbol) in seen or asset_class(venue, symbol) not in {"equity", "etf"}:
                    continue
                seen.add((venue, symbol))
                if self.stop.wait(.2):
                    return
                try:
                    end = pd.Timestamp.utcnow()
                    self.registry.get(venue).fetch_bars(symbol, "1d", end-pd.Timedelta(days=365), end)
                except Exception:
                    # Coverage reports the last actual session, never a made-up price.
                    continue

    def warm_hours(self, market):
        """Keep the blue-chip hourly history rolling after the corresponding close."""
        from quantit.data.daily_store import cutoff
        members = json.loads(Path(__file__).with_name("blue_chips.json").read_text())
        path = self.store.path.with_name("hourly.sqlite3")
        ready = set()
        if path.exists():
            zone = self.registry.get(market).timezone
            close = (cutoff(market) + pd.Timedelta(hours=16)).tz_localize(zone).timestamp()
            with closing(sqlite3.connect(path)) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='hourly'").fetchone():
                    ready = {r[0] for r in db.execute(
                        "SELECT DISTINCT symbol FROM hourly WHERE venue=? AND finished>=?", (market,close))}

        for row in members:
            if row["market"] != market or row["symbol"] in ready:
                continue
            if self.stop.wait(.35):
                return
            end = pd.Timestamp.utcnow()
            try:
                self.registry.get(market).fetch_bars(row["symbol"], "1h", end-pd.Timedelta(days=365), end)
            except ValueError:
                logging.getLogger(__name__).warning("Missing hourly bars: %s", row["symbol"])

    def schedule(self):
        # One pass after US close and one after Asian closes, Shanghai time.
        def loop():
            last = None
            while not self.stop.is_set():
                now = pd.Timestamp.now(tz="Asia/Shanghai")
                slot = (str(now.date()), now.hour >= 17)
                if now.hour >= 6 and slot != last and not self.running:
                    try:
                        if self.store is not None:
                            from quantit.paper.trend_books import run
                            run(self.store, refresh=True)
                        for worker in self.workers:
                            worker.start()
                            while worker.running and not self.stop.wait(1):
                                pass
                            if self.stop.is_set():
                                return
                        self.warm_baskets()
                        if self.store is not None:
                            self.warm_hours("hk" if slot[1] else "us")
                        last = slot
                    except Exception:
                        logging.getLogger(__name__).exception("Watch update failed, retrying in five minutes")
                self.stop.wait(300)
        threading.Thread(target=loop, daemon=True, name="watchlist-clock").start()


def hourly_chart(registry, market, symbol, method):
    if market not in ("us", "hk"):
        raise HTTPException(422, "小时观察暂支持美股和港股")
    end = pd.Timestamp.utcnow()
    try:
        df = registry.get(market).fetch_bars(symbol, "1h", end-pd.Timedelta(days=365), end)
    except ValueError as exc:
        raise HTTPException(503, str(exc)) from exc
    a, b = pair_spec(method)
    if len(df) < max(a[1], b[1])+1:
        raise HTTPException(422, "已完成小时线不足，无法计算本组合")
    first, second = (evaluate_line(df.close, line) for line in (a,b))
    gap = (second-first)/df.close
    tail = df.tail(300)
    lines = [dict(id=key, label=spec[3], color=color,
                  points=[dict(time=t.isoformat(),value=float(v)) for t,v in values.tail(300).dropna().items()])
             for key,spec,color,values in [("A",a,"#2563eb",first),("B",b,"#c26b18",second)]]
    return dict(symbol=symbol, market=market, interval="1h", count=len(df),
                asof=df.attrs["through"], saved=df.attrs["hourly_saved"],
                gap_label=f"{gap.iloc[-1]:+.2%}", previous_gap=f"{gap.iloc[-2]:+.2%}",
                series=lines, bars=[dict(time=t.isoformat(), **row.to_dict()) for t,row in tail.iterrows()])


def attach_watchlist_signal_routes(app: FastAPI, registry, store=None) -> None:
    workers = {key: WatchScanner(registry, key, store) for key in METHODS}
    from quantit.paper.trend_books import POOL
    trend_pool = [dict(market=market, **item) for market, entries in json.loads(POOL.read_text()).items()
                  for item in entries]
    blue_pool = json.loads(Path(__file__).with_name("blue_chips.json").read_text())
    scanner = workers["poly"]
    base_pool = set(map(tuple, scanner.universe))
    if store is not None:
        for worker in workers.values():
            worker.universe.extend([r["market"], r["symbol"]] for r in trend_pool
                                   if (r["market"], r["symbol"]) not in base_pool)
            for r in blue_pool:
                pair = [r["market"],r["symbol"]]
                if pair not in worker.universe:
                    worker.universe.append(pair)
    scanner.positions = getattr(getattr(app.state, "broker", None), "list_positions", None)
    scanner.workers = list(workers.values())
    for worker in scanner.workers:
        worker.stop = scanner.stop

    custom = {}
    custom_lock = threading.Lock()

    def worker_for(method):
        if method in workers:
            return workers[method]
        pair_spec(method)
        with custom_lock:
            if method not in custom:
                if len(custom) >= 32:
                    idle = next((k for k,v in custom.items() if not v.running), None)
                    if idle is None:
                        raise HTTPException(429, "正在计算其他组合，请稍后重试")
                    custom.pop(idle)
                worker = WatchScanner(registry, method, store)
                worker.stop = scanner.stop
                worker.universe = scanner.universe
                custom[method] = worker
            return custom[method]

    def scope(trend, blue):
        if trend and blue:
            raise HTTPException(422, "请选择一个股票池")
        pool = blue_pool if blue else trend_pool if trend else []
        allowed = {(r["market"],r["symbol"]) for r in pool} if pool else base_pool
        return pool, allowed

    @app.get("/api/v1/trend-books")
    def trend_books():
        from quantit.paper.trend_books import reports
        return reports(store) if store is not None else []

    app.state.scanner = scanner

    @app.get("/api/v1/desk/daily")
    def saved_daily(market: str, symbol: str):
        try:
            adapter = registry.get(venue_of(market))
            canonical = adapter.normalize_symbol(symbol)
        except (KeyError, ValueError) as exc:
            raise HTTPException(400, "市场或代码无效") from exc
        if not re.fullmatch(r"[A-Za-z0-9.^=_-]+", canonical):
            raise HTTPException(400, "代码格式错误")
        frame, source = saved_bars(adapter, canonical)
        if frame is None:
            raise HTTPException(404, "没有已保存日线")
        return dict(source=source, bars=[dict(time=_bar_date(day),
            **{k: float(row[k]) for k in ("open", "high", "low", "close")},
            volume=float(row["volume"]) if pd.notna(row.get("volume")) else 0)
            for day, row in frame.iterrows()])

    @app.get("/api/v1/watchlist/snapshot")
    def snapshot(method: Method = "poly", trend: bool = False, blue: bool = False):
        scanner = worker_for(method)
        from quantit.data.daily_store import cutoff
        pool, allowed = scope(trend, blue)
        dates = {v: str(cutoff(v).date()) for v in ("us","hk","cn")}
        items = [dict(r, stale=r["asof"] < dates[r["market"]]) for r in latest_snapshot(method)
                 if (r["market"], r["symbol"]) in allowed]
        symbols = {sym for _, sym in allowed}
        with scanner.lock:
            return dict(items=items, pool=pool, skipped=scanner.skipped,
                        running=scanner.running, done=scanner.done, batch_size=scanner.batch_size,
                        errors={s:e for s,e in scanner.errors.items() if s in symbols}, total=len(allowed))

    @app.post("/api/v1/watchlist/refresh")
    def refresh(failed_only: bool = False, method: Method = "poly", trend: bool = False, blue: bool = False):
        scanner = worker_for(method)
        scanner.start(failed_only, scope(trend, blue)[1])
        return {"running": scanner.running}

    @app.get("/api/v1/watchlist/chart")
    def chart(market: str, symbol: str, method: Method = "poly", interval: str = "1d"):
        pair_spec(method)
        if [market, symbol] not in scanner.universe:
            raise HTTPException(404, "不在观察池")
        if interval == "1h":
            return hourly_chart(registry, market, symbol, method)
        if interval != "1d":
            raise HTTPException(422, "不支持该观察周期")
        return compute_one(registry, market, symbol, DEFAULT_ENTRY, DEFAULT_SELL, chart=True, method=method)

    @app.post("/api/v1/watchlist/signals")
    def watchlist_signals(body: WatchSignalsIn):
        if not body.items:
            return {"rule": _rule_meta(body.entry, body.sell), "items": []}
        if len(body.items) > 300:
            raise HTTPException(status_code=400, detail="一次最多 300 个标的")
        entry = float(body.entry)
        sell = float(body.sell)
        results: List[Optional[dict]] = [None] * len(body.items)

        def job(i: int, item: WatchItem):
            return i, compute_one(registry, item.market, item.symbol, entry, sell)

        workers = min(3, max(1, len(body.items)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [pool.submit(job, i, item) for i, item in enumerate(body.items)]
            for fut in as_completed(futs):
                i, row = fut.result()
                results[i] = row
        return {"rule": _rule_meta(entry, sell), "items": results}

    @app.get("/api/v1/watchlist/signals")
    def watchlist_signal_one(
        market: str,
        symbol: str,
        entry: float = Query(DEFAULT_ENTRY, gt=0, allow_inf_nan=False),
        sell: float = Query(DEFAULT_SELL, gt=0, allow_inf_nan=False),
    ):
        row = compute_one(registry, market, symbol, float(entry), float(sell))
        return {"rule": _rule_meta(entry, sell), "item": row}
