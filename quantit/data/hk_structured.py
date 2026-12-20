"""HKEX 5-digit warrant / CBBC bars. Yahoo often has no history for these codes."""

from __future__ import annotations

import json
import urllib.request
from datetime import datetime

import pandas as pd

from zoneinfo import ZoneInfo

from quantit.data.provider import DataProvider, FailoverProvider, YahooFinanceProvider
from quantit.markets.assets import asset_class

_EM_KLINE = (
    "https://push2his.eastmoney.com/api/qt/stock/kline/get"
    "?secid=116.{code}&fields1=f1,f2,f3,f4,f5,f6"
    "&fields2=f51,f52,f53,f54,f55,f56,f57,f58"
    "&klt=101&fqt=1&lmt=800&end=20500000"
)

# Eastmoney only returns the latest ~800 sessions. If a request starts earlier than
# the served history (plus a pad), treat it as uncovered so a FailoverProvider hands
# the long window (e.g. 2012 walk-forward research) to Yahoo.
_COVERAGE_PAD_DAYS = 10


def parse_eastmoney_klines(klines: list[str]) -> pd.DataFrame:
    """Parse Eastmoney daily kline strings: date,open,close,high,low,volume,..."""
    rows: list[dict] = []
    for raw in klines:
        parts = str(raw).split(",")
        if len(parts) < 6:
            continue
        rows.append(
            {
                "date": pd.Timestamp(parts[0]),
                "open": float(parts[1]),
                "close": float(parts[2]),
                "high": float(parts[3]),
                "low": float(parts[4]),
                "volume": float(parts[5]),
            }
        )
    if not rows:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    df = pd.DataFrame(rows).set_index("date").sort_index()
    return df[["open", "high", "low", "close", "volume"]]


class EastmoneyHKStructuredProvider(DataProvider):
    """Daily OHLCV for HKEX derivative warrants and CBBCs via Eastmoney."""

    def fetch(
        self,
        symbol: str,
        start: str | datetime,
        end: str | datetime,
        interval: str = "1d",
    ) -> pd.DataFrame:
        if interval != "1d":
            raise ValueError(f"HK structured products only support 1d bars, got {interval!r}")
        digits = symbol.split(".")[0]
        code = f"{int(digits):05d}" if digits.isdigit() else digits
        url = _EM_KLINE.format(code=code)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 QuantiT"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"No data returned for {symbol} ({start} to {end})") from exc
        data = payload.get("data") or {}
        klines = data.get("klines") or []
        df = parse_eastmoney_klines(klines)
        if df.empty:
            raise ValueError(f"No data returned for {symbol} ({start} to {end})")
        start_ts = pd.Timestamp(start).normalize()
        end_ts = pd.Timestamp(end).normalize() + pd.Timedelta(days=1)
        df = df[(df.index >= start_ts) & (df.index < end_ts)]
        if df.empty:
            raise ValueError(f"No data returned for {symbol} ({start} to {end})")
        if df.index.min() > start_ts + pd.Timedelta(days=_COVERAGE_PAD_DAYS):
            raise ValueError(
                f"{symbol}: Eastmoney history starts {df.index.min().date()}, "
                f"does not cover {start_ts.date()}"
            )
        return df


class EastmoneyHKProvider(EastmoneyHKStructuredProvider):
    """Daily OHLCV for any HK symbol (equity, ETF, or warrant) via Eastmoney.

    Preferred over Yahoo for HK because it is not rate-limited; long windows
    raise so a FailoverProvider can send them to Yahoo.
    """




_YAHOO_CHART = (
    "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    "?period1={period1}&period2={period2}&interval=1d&events=div%2Csplit&includeAdjustedClose=true"
)
_TENCENT_HK = (
    "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
    "?param=hk{code},day,{start},{end},2000,qfq"
)


def _as_utc_seconds(value: str | datetime) -> int:
    ts = pd.Timestamp(value)
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    else:
        ts = ts.tz_convert("UTC")
    return int(ts.timestamp())


def _slice_daily(df: pd.DataFrame, start: str | datetime, end: str | datetime, symbol: str) -> pd.DataFrame:
    if df.empty:
        raise ValueError(f"No data returned for {symbol} ({start} to {end})")
    start_ts = pd.Timestamp(start).tz_localize(None).normalize() if pd.Timestamp(start).tzinfo is None else pd.Timestamp(start).tz_convert(None).normalize()
    end_ts = pd.Timestamp(end)
    end_ts = end_ts.tz_localize(None).normalize() if end_ts.tzinfo is None else end_ts.tz_convert(None).normalize()
    end_ts = end_ts + pd.Timedelta(days=1)
    df = df[(df.index >= start_ts) & (df.index < end_ts)]
    if df.empty:
        raise ValueError(f"No data returned for {symbol} ({start} to {end})")
    return df


def parse_yahoo_chart(payload: dict, symbol: str) -> pd.DataFrame:
    """Daily OHLCV from Yahoo's chart endpoint, dividend-adjusted like yfinance auto_adjust."""
    result = ((payload or {}).get("chart") or {}).get("result") or []
    if not result:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    node = result[0]
    timestamps = node.get("timestamp") or []
    quote = ((node.get("indicators") or {}).get("quote") or [{}])[0]
    adj_nodes = (node.get("indicators") or {}).get("adjclose") or []
    adj = (adj_nodes[0].get("adjclose") if adj_nodes else None) or []
    rows = []
    for i, ts in enumerate(timestamps):
        close = (quote.get("close") or [None])[i] if i < len(quote.get("close") or []) else None
        if close is None:
            continue
        factor = 1.0
        if i < len(adj) and adj[i] is not None and close:
            factor = float(adj[i]) / float(close)
        local = pd.Timestamp(int(ts), unit="s", tz="UTC").tz_convert(ZoneInfo("Asia/Hong_Kong")).tz_localize(None).normalize()
        rows.append(
            {
                "date": local,
                "open": float((quote.get("open") or [close])[i]) * factor,
                "high": float((quote.get("high") or [close])[i]) * factor,
                "low": float((quote.get("low") or [close])[i]) * factor,
                "close": float(close) * factor,
                "volume": float((quote.get("volume") or [0])[i] or 0),
            }
        )
    if not rows:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    df = pd.DataFrame(rows).set_index("date").sort_index()
    df = df[~df.index.duplicated(keep="last")]
    return df[["open", "high", "low", "close", "volume"]]


class YahooChartProvider(DataProvider):
    """HK daily bars from Yahoo's chart endpoint.

    yfinance is often rate-limited even when this chart URL still returns data.
    Prices are scaled by adjclose/close so they match YahooFinanceProvider(auto_adjust=True).
    """

    def fetch(
        self,
        symbol: str,
        start: str | datetime,
        end: str | datetime,
        interval: str = "1d",
    ) -> pd.DataFrame:
        if interval != "1d":
            raise ValueError(f"Yahoo chart fallback supports daily bars only, got {interval!r}")
        period1 = _as_utc_seconds(pd.Timestamp(start).normalize() - pd.Timedelta(days=1))
        period2 = _as_utc_seconds(pd.Timestamp(end).normalize() + pd.Timedelta(days=2))
        url = _YAHOO_CHART.format(symbol=symbol, period1=period1, period2=period2)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"No data returned for {symbol} ({start} to {end}): {exc}") from exc
        df = parse_yahoo_chart(payload, symbol)
        return _slice_daily(df, start, end, symbol)


def _tencent_hk_code(symbol: str) -> str:
    digits = symbol.split(".")[0]
    if not digits.isdigit():
        raise ValueError(f"Tencent HK fallback needs a numeric code, got {symbol!r}")
    return f"{int(digits):05d}"


def parse_tencent_hk(payload: dict, symbol: str) -> pd.DataFrame:
    code = _tencent_hk_code(symbol)
    node = ((payload or {}).get("data") or {}).get(f"hk{code}") or {}
    rows_raw = node.get("qfqday") or node.get("day") or []
    rows = []
    for raw in rows_raw:
        if not isinstance(raw, (list, tuple)) or len(raw) < 6:
            continue
        rows.append(
            {
                "date": pd.Timestamp(raw[0]),
                "open": float(raw[1]),
                "close": float(raw[2]),
                "high": float(raw[3]),
                "low": float(raw[4]),
                "volume": float(raw[5]),
            }
        )
    if not rows:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    df = pd.DataFrame(rows).set_index("date").sort_index()
    return df[["open", "high", "low", "close", "volume"]]


class TencentHKProvider(DataProvider):
    """HK daily bars from Tencent. Used only after Eastmoney and Yahoo chart fail."""

    def fetch(
        self,
        symbol: str,
        start: str | datetime,
        end: str | datetime,
        interval: str = "1d",
    ) -> pd.DataFrame:
        if interval != "1d":
            raise ValueError(f"Tencent HK fallback supports daily bars only, got {interval!r}")
        start_s = pd.Timestamp(start).strftime("%Y-%m-%d")
        end_s = pd.Timestamp(end).strftime("%Y-%m-%d")
        url = _TENCENT_HK.format(code=_tencent_hk_code(symbol), start=start_s, end=end_s)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"No data returned for {symbol} ({start} to {end}): {exc}") from exc
        df = parse_tencent_hk(payload, symbol)
        return _slice_daily(df, start, end, symbol)


class HKMarketProvider(DataProvider):
    """Eastmoney, then Yahoo chart, Tencent, and yfinance, for equities/ETFs; Eastmoney for 5-digit warrants/CBBCs."""

    def __init__(
        self,
        equity: DataProvider | None = None,
        structured: DataProvider | None = None,
    ) -> None:
        if equity is None:
            equity = FailoverProvider(
                EastmoneyHKProvider(),
                FailoverProvider(
                    YahooChartProvider(),
                    FailoverProvider(TencentHKProvider(), YahooFinanceProvider()),
                ),
            )
        self.equity = equity
        self.structured = structured or EastmoneyHKStructuredProvider()

    def fetch(
        self,
        symbol: str,
        start: str | datetime,
        end: str | datetime,
        interval: str = "1d",
    ) -> pd.DataFrame:
        if asset_class("hk", symbol) == "warrant":
            return self.structured.fetch(symbol, start, end, interval)
        return self.equity.fetch(symbol, start, end, interval)
