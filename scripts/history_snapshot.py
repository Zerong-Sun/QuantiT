"""Stage a new, closed-day Yahoo chart bundle. Does not run or edit any book."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import time

import numpy as np
import pandas as pd
import requests

from quantit.paper.history_data import atomic_json, digest, request_symbols
from scripts.run_history_service import close_key, download_cycle


def chart_frame(result, symbol, start, end, *, verify_close=None):
    """Align actions on the exchange date before the usual history-data checks."""
    meta = result["meta"]
    if meta["symbol"] != symbol or meta["dataGranularity"] != "1d":
        raise ValueError("Unexpected instrument or interval")
    zone = meta["exchangeTimezoneName"]

    def sessions(stamps):
        return pd.to_datetime(stamps, unit="s", utc=True).tz_convert(zone).tz_localize(None).normalize()

    index = sessions(result["timestamp"])
    if not index.is_unique or not index.is_monotonic_increasing:
        raise ValueError("Malformed session index")
    indicators = result["indicators"]
    frame = pd.DataFrame(indicators["quote"][0], index=index)
    frame["adj_close"] = indicators["adjclose"][0]["adjclose"]
    frame = frame.loc[start:end, ["open", "high", "low", "close", "adj_close", "volume"]]
    # Yahoo can return an entirely blank holiday. A partial row is an error.
    frame = frame.dropna(how="all")
    if (symbol.endswith(".HK") and not frame.empty and frame.index[-1].date() == end
            and frame.iloc[-1][["close", "adj_close"]].isna().all() and verify_close):
        # Use only a final-session exchange quote corroborated by a second source.
        observed = sessions([meta["regularMarketTime"]])[0]
        if observed.date() != end or observed != index[-1]:
            raise ValueError("Stale market quote")
        price = float(meta["regularMarketPrice"])
        verify_close(symbol, end, frame.iloc[-1], price)
        frame.loc[observed, ["close", "adj_close"]] = price
    if frame.empty or not np.isfinite(frame.to_numpy(dtype=float)).all() or (frame.adj_close <= 0).any():
        raise ValueError(f"{symbol}: incomplete raw quote")
    frame.index.name = "Date"
    frame["dividends"] = 0.0
    frame["stock_splits"] = 0.0
    for kind, events in result.get("events", {}).items():
        for event in events.values():
            day = sessions([event["date"]])[0]
            if not start <= day.date() <= end:
                continue
            if day not in frame.index:
                raise ValueError(f"Unmatched {kind} on {day.date()}")
            if kind == "dividends":
                amount = float(event["amount"])
                if not np.isfinite(amount) or amount < 0:
                    raise ValueError("Invalid dividend")
                frame.loc[day, "dividends"] += amount
            elif kind == "splits":
                ratio = float(event["numerator"]) / float(event["denominator"])
                if not np.isfinite(ratio) or ratio <= 0 or frame.loc[day, "stock_splits"]:
                    raise ValueError("Invalid or repeated split")
                frame.loc[day, "stock_splits"] = ratio
            else:
                raise ValueError(f"Review unknown action {kind}")
    return frame


def stage(feed: Path, start: date, end: date):
    cutoff = min(date.fromisoformat(x[2:]) for x in close_key(datetime.now(timezone.utc)).split("_"))
    if not start <= end <= cutoff:
        raise ValueError("Choose a completed date common to all three markets")
    feed.mkdir(parents=True, exist_ok=False)
    source = feed / "chart"
    source.mkdir()
    symbols = request_symbols(None)
    begin = start - timedelta(days=600)
    params = dict(interval="1d", events="div,splits,capitalGains",
                  period1=int(pd.Timestamp(begin - timedelta(days=1), tz="UTC").timestamp()),
                  period2=int(pd.Timestamp(end + timedelta(days=1), tz="UTC").timestamp()))

    def confirm(symbol, day, bar, price):
        code = "hk" + symbol.split(".")[0].zfill(5)
        response = requests.get("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
                                params={"param": f"{code},day,,,10,"}, timeout=(5, 20))
        response.raise_for_status()
        row = response.json()["data"][code]["day"][-1]
        expected = [bar.open, price, bar.high, bar.low, bar.volume]
        if row[0] != str(day) or not np.allclose(list(map(float, row[1:6])), expected, rtol=0, atol=0.0001):
            raise ValueError(f"{symbol}: independent OHLCV disagrees")
        (source / f"{symbol}-tencent.json").write_bytes(response.content)

    def fetch(symbol):
        filename = symbol.replace("^", "_").replace("=", "_")
        time.sleep(0.35)
        response = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
                                params=params, headers={"User-Agent": "Mozilla/5.0"}, timeout=(5, 25))
        response.raise_for_status()
        raw = source / (filename + ".json")
        raw.write_bytes(response.content)
        frame = chart_frame(response.json()["chart"]["result"][0], symbol, begin, end, verify_close=confirm)
        frame.to_parquet(feed / (filename + ".parquet"))
        record = dict(file=str(raw.relative_to(feed)), sha256=digest(raw))
        cross = source / f"{symbol}-tencent.json"
        if cross.is_file():
            record["verified_close"] = dict(file=str(cross.relative_to(feed)), sha256=digest(cross),
                                             day=str(end), source="Yahoo regularMarketPrice + Tencent OHLCV")
        return record

    # Test availability before requesting the full universe.
    first = next(iter(symbols))
    evidence = {first: fetch(first)}
    others = list(symbols)[1:]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for symbol, row in zip(others, pool.map(fetch, others)):
            evidence[symbol] = row
    # Frozen downloader accepts pre-staged raw files. Reuse its price, action,
    # independent CN cross-checks and checksums without modifying the contract.
    report = download_cycle(feed, symbols, str(start), str(end))
    report.update(chart=evidence, chart_params=params)
    atomic_json(feed / "manifest.json", report)
    failures = {}
    for symbol, row in report["symbols"].items():
        hard = [issue for issue in row.get("quality_issues", []) if issue.get("severity") != "warning"]
        if row.get("error") or hard or (not row.get("delisted") and row["last"] != str(end)):
            failures[symbol] = row.get("error") or hard or f"Last session {row['last']}"
    if failures:
        raise ValueError(f"Review incomplete feed before replay: {failures}")
    print(feed, len(evidence), "verified files")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("feed", type=Path, help="New directory, never an existing snapshot")
    parser.add_argument("--start", type=date.fromisoformat, default=date(2026, 7, 1))
    parser.add_argument("--end", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    stage(args.feed, args.start, args.end)
