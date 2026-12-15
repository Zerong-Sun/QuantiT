"""Benchmark index catalog and OHLCV fetch with explicit ETF fallbacks."""

from __future__ import annotations

from pathlib import Path

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from quantit.data.cache import DataCache


@dataclass(frozen=True)
class IndexSpec:
    id: str
    name: str
    region: str
    primary_symbol: str
    primary_kind: str  # index | etf
    fallback_symbol: Optional[str] = None
    fallback_kind: Optional[str] = None
    fallback_note: Optional[str] = None
    provider: str = "yahoo"  # yahoo | akshare | cache


INDEX_SPECS: List[IndexSpec] = [
    IndexSpec("sse", "上证综指", "CN", "000001.SS", "index"),
    IndexSpec(
        "csi300",
        "沪深300",
        "CN",
        "000300.SS",
        "index",
        fallback_symbol="510300.SS",
        fallback_kind="etf",
        fallback_note="指数本身行情不足时改用沪深300 ETF 510300.SS，已标明为 ETF，不是指数点位。",
        provider="yahoo",
    ),
    IndexSpec("szse", "深证成指", "CN", "399001.SZ", "index"),
    IndexSpec(
        "chinext",
        "创业板指",
        "CN",
        "399006.SZ",
        "index",
        fallback_symbol="159915.SZ",
        fallback_kind="etf",
        fallback_note="指数本身行情不足时改用创业板 ETF 159915.SZ，已标明为 ETF。",
    ),
    IndexSpec("hsi", "恒生指数", "HK", "^HSI", "index"),
    IndexSpec(
        "hstech",
        "恒生科技",
        "HK",
        "^HSTECH",
        "index",
        fallback_symbol="3033.HK",
        fallback_kind="etf",
        fallback_note="^HSTECH 不可用时改用恒生科技 ETF 3033.HK，已标明为 ETF。",
    ),
    IndexSpec("spx", "标普500", "US", "^GSPC", "index"),
    IndexSpec("ixic", "纳斯达克综合", "US", "^IXIC", "index"),
    IndexSpec("ndx", "纳斯达克100", "US", "^NDX", "index"),
    IndexSpec("dji", "道琼斯工业", "US", "^DJI", "index"),
]


def _normalize_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    df = df.copy()
    if isinstance(df.columns, pd.MultiIndex):
        # yfinance sometimes returns (Price, Ticker) pairs.
        level0 = [str(c[0]).lower() for c in df.columns]
        df.columns = level0
    else:
        df.columns = [str(c).lower() for c in df.columns]
    # Prefer raw close; drop adjusted close to avoid duplicate names.
    drop_cols = [c for c in df.columns if c in {"adj close", "adj_close"}]
    if drop_cols:
        df = df.drop(columns=drop_cols)
    # If somehow only adj close existed, recover as close.
    if "close" not in df.columns and "adj close" in [str(c).lower() for c in df.columns]:
        pass
    # Deduplicate column labels by keeping first occurrence.
    if df.columns.duplicated().any():
        df = df.loc[:, ~df.columns.duplicated(keep="first")]
    for col in ("open", "high", "low", "close", "volume"):
        if col not in df.columns:
            if col == "volume":
                df[col] = 0.0
            else:
                raise ValueError(f"missing column {col}")
    out = df[["open", "high", "low", "close", "volume"]].apply(pd.to_numeric, errors="coerce")
    out.index = pd.to_datetime(out.index)
    if getattr(out.index, "tz", None) is not None:
        out.index = out.index.tz_localize(None)
    out = out[~out.index.duplicated(keep="last")].sort_index()
    out = out.dropna(subset=["close"])
    return out


def _yahoo_history(symbol: str, start: str, end: str) -> pd.DataFrame:
    import yfinance as yf

    ticker = yf.Ticker(symbol)
    raw = ticker.history(start=start, end=end, auto_adjust=False)
    return _normalize_ohlcv(raw)


def _akshare_cn_index(symbol: str, start: str, end: str) -> pd.DataFrame:
    import akshare as ak

    code = symbol.split(".")[0]
    start_s = pd.Timestamp(start).strftime("%Y%m%d")
    end_s = pd.Timestamp(end).strftime("%Y%m%d")
    try:
        raw = ak.index_zh_a_hist(symbol=code, period="daily", start_date=start_s, end_date=end_s)
    except Exception:
        prefix = "sh" if symbol.endswith(".SS") or code.startswith("000") else "sz"
        raw = ak.stock_zh_index_daily_em(symbol=f"{prefix}{code}")
    if raw is None or raw.empty:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    colmap = {}
    for c in raw.columns:
        cl = str(c)
        if "日期" in cl or cl.lower() == "date":
            colmap[c] = "date"
        elif "开盘" in cl or cl.lower() == "open":
            colmap[c] = "open"
        elif "收盘" in cl or cl.lower() == "close":
            colmap[c] = "close"
        elif "最高" in cl or cl.lower() == "high":
            colmap[c] = "high"
        elif "最低" in cl or cl.lower() == "low":
            colmap[c] = "low"
        elif "成交量" in cl or cl.lower() == "volume":
            colmap[c] = "volume"
    raw = raw.rename(columns=colmap)
    if "date" not in raw.columns:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    raw["date"] = pd.to_datetime(raw["date"])
    raw = raw.set_index("date")
    out = _normalize_ohlcv(raw)
    start_ts, end_ts = pd.Timestamp(start), pd.Timestamp(end)
    return out.loc[(out.index >= start_ts) & (out.index <= end_ts)]


INDEX_CACHE_DIR = Path.home() / ".quantit" / "indices_cache"


def _cache_path(symbol: str) -> Path:
    INDEX_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return INDEX_CACHE_DIR / (symbol.replace("/", "_").replace("^", "_") + "_1d.parquet")


def _read_index_cache(symbol: str) -> pd.DataFrame:
    path = _cache_path(symbol)
    if not path.exists():
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    try:
        return _normalize_ohlcv(pd.read_parquet(path))
    except Exception:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])


def _write_index_cache(symbol: str, df: pd.DataFrame) -> None:
    # Dedicated cache for the index page only; never touches the shared paper cache.
    if df is None or df.empty:
        return
    try:
        df.to_parquet(_cache_path(symbol))
    except Exception:
        pass


def _slice(df: pd.DataFrame, start: str, end: str) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    start_ts = pd.Timestamp(start)
    end_ts = pd.Timestamp(end) + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
    return df.loc[(df.index >= start_ts) & (df.index <= end_ts)]


def _ak_sina_cn_index(symbol: str) -> pd.DataFrame:
    """Sina daily index history via akshare (works when Eastmoney refuses connections)."""
    import akshare as ak

    code, suffix = symbol.split(".")
    prefix = "sz" if suffix.upper() == "SZ" else "sh"
    raw = ak.stock_zh_index_daily(symbol=prefix + code)
    if raw is None or raw.empty:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    raw = raw.copy()
    raw["date"] = pd.to_datetime(raw["date"])
    return _normalize_ohlcv(raw.set_index("date"))


def _ak_sina_hk_index(symbol: str) -> pd.DataFrame:
    import akshare as ak

    raw = ak.stock_hk_index_daily_sina(symbol=symbol)
    if raw is None or raw.empty:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    raw = raw.copy()
    raw["date"] = pd.to_datetime(raw["date"])
    return _normalize_ohlcv(raw.set_index("date"))


def _is_cn_index(symbol: str) -> bool:
    return symbol.endswith((".SS", ".SZ")) and symbol[:3] in {"000", "399"}


US_SINA = {"^GSPC": ".INX", "^IXIC": ".IXIC", "^NDX": ".NDX", "^DJI": ".DJI"}


def _ak_sina_us_index(symbol):
    import akshare as ak
    raw = ak.index_us_stock_sina(symbol=US_SINA[symbol])
    return _normalize_ohlcv(raw.set_index("date"))


def _fetch_symbol(symbol: str, start: str, end: str, prefer: str = "yahoo") -> Tuple[pd.DataFrame, List[str]]:
    notes: List[str] = []
    attempts = []
    import time
    cached = _read_index_cache(symbol)
    path = _cache_path(symbol)
    if not cached.empty and path.exists() and time.time() - path.stat().st_mtime < 900:
        subset = _slice(cached, start, end)
        if len(subset) >= 5:
            return subset, [f"{symbol} 本地指数缓存，截至 {subset.index[-1].date()}"]
    if symbol in US_SINA:
        attempts.append(("akshare-sina", lambda: _ak_sina_us_index(symbol)))
        attempts.append(("yahoo", lambda: _yahoo_history(symbol, start, end)))
    elif symbol.upper() in {"^HSTECH", "^HSI"}:
        attempts.append(("akshare-sina", lambda: _ak_sina_hk_index(symbol[1:])))
        attempts.append(("yahoo", lambda: _yahoo_history(symbol, start, end)))
    elif _is_cn_index(symbol):
        attempts.append(("akshare-sina", lambda: _ak_sina_cn_index(symbol)))
        attempts.append(("yahoo", lambda: _yahoo_history(symbol, start, end)))
        attempts.append(("akshare-em", lambda: _akshare_cn_index(symbol, start, end)))
    else:
        attempts.append(("yahoo", lambda: _yahoo_history(symbol, start, end)))

    best = pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    best_src = ""
    for name, fn in attempts:
        try:
            df = fn()
        except Exception as exc:
            notes.append(f"{symbol} {name} 失败：{type(exc).__name__}")
            continue
        if df is None:
            continue
        if len(df) > len(best):
            best, best_src = df, name
        if len(df) >= 5 and not cached.empty and cached.index.min() <= df.index.min():
            break
        if len(df) >= 5 and df.index.min() <= pd.Timestamp(start) + pd.Timedelta(days=10):
            break
        if len(df) >= 5:
            # Keep, but try other sources in case they reach further back.
            continue

    if len(best) >= 5:
        if not cached.empty:
            merged = pd.concat([cached, best]).sort_index(kind="stable")
            merged = merged[~merged.index.duplicated(keep="last")]
            best = _normalize_ohlcv(merged)
        _write_index_cache(symbol, best)
    elif not cached.empty:
        notes.append(f"{symbol} 在线未取到足够数据，使用指数页本地缓存 {len(cached)} 根")
        best = cached
    else:
        # Last resort: read (never write) the shared cache if it has this symbol.
        try:
            shared = DataCache().get(symbol, "1d")
        except Exception:
            shared = None
        if shared is not None and not shared.empty:
            best = _normalize_ohlcv(shared)
            notes.append(f"{symbol} 在线未取到数据，读取共享缓存 {len(best)} 根")
    if best_src:
        notes.append(f"{symbol} 来源：{best_src}")
    return _slice(best, start, end), notes


def list_indices() -> List[Dict[str, Any]]:
    return [
        {
            "id": s.id,
            "name": s.name,
            "region": s.region,
            "primary_symbol": s.primary_symbol,
            "primary_kind": s.primary_kind,
            "fallback_symbol": s.fallback_symbol,
            "fallback_kind": s.fallback_kind,
            "fallback_note": s.fallback_note,
        }
        for s in INDEX_SPECS
    ]


def fetch_index_bars(
    index_id: str,
    start: str = "2000-01-01",
    end: Optional[str] = None,
) -> Dict[str, Any]:
    spec = next((s for s in INDEX_SPECS if s.id == index_id), None)
    if spec is None:
        raise KeyError(index_id)
    end = end or pd.Timestamp.utcnow().strftime("%Y-%m-%d")
    notes: List[str] = []
    df, n1 = _fetch_symbol(spec.primary_symbol, start, end)
    notes.extend(n1)
    used_symbol = spec.primary_symbol
    used_kind = spec.primary_kind
    if len(df) < 5 and spec.fallback_symbol:
        fb, n2 = _fetch_symbol(spec.fallback_symbol, start, end)
        notes.extend(n2)
        if len(fb) >= 5:
            df = fb
            used_symbol = spec.fallback_symbol
            used_kind = spec.fallback_kind or "etf"
            if spec.fallback_note:
                notes.append(spec.fallback_note)
    if used_kind == "etf":
        notes.append(f"当前展示为 ETF {used_symbol}，不是指数本身。")
    bars = []
    for idx, row in df.iterrows():
        vals = [row["open"], row["high"], row["low"], row["close"]]
        if any(pd.isna(v) for v in vals):
            continue
        bars.append(
            {
                "time": pd.Timestamp(idx).strftime("%Y-%m-%d"),
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row.get("volume") or 0.0),
            }
        )
    if bars and pd.Timestamp(bars[0]["time"]) > pd.Timestamp(start) + pd.Timedelta(days=10):
        notes.append(f"请求起点 {start}，但该{'ETF' if used_kind == 'etf' else '指数'}实际数据从 {bars[0]['time']} 开始；更早没有数据，不补造。")
    return {
        "id": spec.id,
        "name": spec.name,
        "region": spec.region,
        "symbol": used_symbol,
        "kind": used_kind,
        "is_etf": used_kind == "etf",
        "bars": bars,
        "notes": notes,
        "count": len(bars),
        "first": bars[0]["time"] if bars else None,
        "last": bars[-1]["time"] if bars else None,
    }
