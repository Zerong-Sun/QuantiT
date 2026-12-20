"""Inputs for the three forward US stock accounts. No orders or fitting.

The research snapshot is read-only. Each forward day has an independent set
of validated raw downloads so that later splits cannot rewrite earlier fills.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
import gzip
from hashlib import sha256
import io
import json
import math
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import time
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests

from quantit.observatory.sources import get_bytes
from quantit.research import equity_data
from . import equity, equity_v2, macro

NY = ZoneInfo("America/New_York")
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/"
MOMENTUM = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Momentum_Factor_CSV.zip"
TREASURY = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
            "daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve"
            "&field_tdr_date_value={year}&page&_format=csv")
TRACKED = ("momentum", "blend", "defensive")
UNIVERSE = 495


def _session(day):
    import exchange_calendars as xc

    dt = date.fromisoformat(day)
    calendar = xc.get_calendar("XNYS")
    if (day != dt.isoformat() or not calendar.is_session(day)
            or pd.Timestamp.now(tz="UTC") < calendar.session_close(day)):
        raise ValueError(f"Expected a completed NYSE session: {day}")
    return dt, calendar.next_session(day).month != dt.month


def _symbol(symbol):
    if not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", symbol):
        raise ValueError(f"Invalid symbol: {symbol}")
    return symbol.replace(".", "-")


def _day(ts):
    return datetime.fromtimestamp(ts, tz=NY).date()


def _execution_bar(raw, symbol, day):
    """Yahoo quote OHLC and cash events use subsequent split-adjusted share units."""
    chart = json.loads(raw)["chart"]
    if chart.get("error") or len(chart["result"] or []) != 1:
        raise ValueError(f"Yahoo chart error for {symbol}")
    series = chart["result"][0]
    meta = series["meta"]
    if (meta["symbol"] != _symbol(symbol) or meta["currency"] != "USD"
            or meta["instrumentType"] != "EQUITY" or meta["dataGranularity"] != "1d"
            or meta["exchangeTimezoneName"] != NY.key):
        raise ValueError(f"Unexpected Yahoo instrument for {symbol}")
    days = [_day(ts) for ts in series["timestamp"]]
    if (not days or days != sorted(set(days)) or day not in days
            or days[-1] > datetime.now(NY).date() or _day(meta["regularMarketTime"]) < days[-1]):
        raise ValueError(f"Missing, stale or duplicated bar for {symbol} on {day}")
    if day == days[-1]:
        import exchange_calendars as xc
        close = xc.get_calendar("XNYS").session_close(day.isoformat()).timestamp()
        if meta["regularMarketTime"] < close - 300:
            raise ValueError(f"Incomplete close for {symbol} on {day}")
    idx = days.index(day)
    quote = series["indicators"]["quote"][0]
    values = {}
    for key in ("open", "close", "low", "high", "volume"):
        column = quote[key]
        if (len(column) != len(days) or column[idx] is None
                or not math.isfinite(column[idx]) or column[idx] <= 0):
            raise ValueError(f"Invalid {key} for {symbol} on {day}")
        values[key] = float(column[idx])
    if not all(values["low"] <= values[k] <= values["high"] for k in ("open", "close")):
        raise ValueError(f"Inconsistent OHLC for {symbol} on {day}")

    split = undo = 1.
    dividend = 0.
    events = series.get("events", {})
    for event in events.get("splits", {}).values():
        effective = _day(event["date"])
        if day <= effective <= days[-1]:
            a, b = event["numerator"], event["denominator"]
            if (not (a > 0 and b > 0 and math.isfinite(a / b)) or effective not in days):
                raise ValueError(f"Invalid split for {symbol} on {effective}")
            if effective == day:
                split *= a / b
            else:
                undo *= a / b
    for event in events.get("dividends", {}).values():
        if _day(event["date"]) == day:
            if not math.isfinite(event["amount"]) or event["amount"] < 0:
                raise ValueError(f"Invalid dividend for {symbol} on {day}")
            dividend += event["amount"]
    bar = dict(open=values["open"] * undo, close=values["close"] * undo,
               split=split, dividend=dividend * undo)
    if not all(math.isfinite(x) for x in bar.values()) or min(bar["open"], bar["close"], split) <= 0:
        raise ValueError(f"Invalid share adjustment for {symbol}")
    return bar


def _save(path, blob):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(blob)
    Path(tmp.name).replace(path)


def _quote(root, day, symbol, monthly, history):
    ticker = _symbol(symbol)
    path = root / "quotes" / f"{symbol}.json.gz"
    cached = path.exists()
    if cached:
        blob = gzip.decompress(path.read_bytes())
    else:
        # Month-end quotes are shared by the close valuation and signal generation.
        span = "5y" if monthly or (datetime.now(NY).date() - day).days >= 25 else "1mo"
        time.sleep(.35)
        response = requests.get(YAHOO + ticker,
                                params={"interval": "1d", "range": span, "events": "div,splits"},
                                headers={"User-Agent": "Mozilla/5.0"}, timeout=(10, 25))
        response.raise_for_status()
        blob = response.content
    bar = _execution_bar(blob, symbol, day)
    value = _prices(blob, symbol, day) if history or (monthly and not cached) else None
    if not cached:
        _save(path, gzip.compress(blob, mtime=0))
    return value if history else bar


def _batch(symbols, fetch):
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {s: pool.submit(fetch, s) for s in sorted(set(symbols))}
        try:
            return {s: job.result() for s, job in jobs.items()}
        finally:
            for job in jobs.values():
                job.cancel()


def bars(day: str, symbols: list[str], root=macro.ROOT) -> dict[str, dict[str, float]]:
    """Per-share USD raw open/close, new/old share ratio and ex-day cash dividend."""
    dt, monthly = _session(day)
    folder = Path(root) / "forward" / "equity" / day
    return _batch(symbols, lambda s: _quote(folder, dt, s, monthly, False))


def _prices(blob, symbol, day):
    values = equity_data._yahoo(blob, symbol).loc[:pd.Timestamp(day)].tail(800)
    if (values.empty or values.index[-1].date() != day or len(values) < 560
            or (values[["open", "close"]] <= 0).any().any() or (values.amount < 0).any()
            or np.isinf(values.to_numpy()).any()):
        raise ValueError(f"Invalid signal history for {symbol} at {day}")
    return values


def _treasury(raw, day):
    """Retain original US Treasury CSVs and provenance for both derived rate series."""
    curves, urls = [], []
    for year in range(day.year - int(day.month <= 2), day.year + 1):
        url = TREASURY.format(year=year)
        blob = get_bytes(url)
        table = pd.read_csv(io.BytesIO(blob), usecols=["Date", "2 Yr", "10 Yr"])
        table.index = pd.to_datetime(table.pop("Date"), format="%m/%d/%Y")
        if (table.empty or table.index.has_duplicates or (table.index.year != year).any()
                or not np.isfinite(table.to_numpy()).all()):
            raise ValueError(f"Invalid Treasury curve for {year}")
        _save(raw / f"treasury-{year}.csv", blob)
        curves.append(table.rename(columns={"2 Yr": "DGS2", "10 Yr": "DGS10"}))
        urls.append(url)
    curve = pd.concat(curves).sort_index()
    if len(curve.loc[:pd.Timestamp(day) - pd.Timedelta(days=5)]) < 22:
        raise ValueError("Too few Treasury observations for the lagged 21-day change")
    for series in ("DGS2", "DGS10"):
        csv = curve[[series]].to_csv(index_label="observation_date").encode()
        macro.parse(series, csv)
        _save(raw / f"{series}.csv", csv)
        _save(raw / f"{series}.url", "\n".join(urls).encode())


def _refresh(folder, day):
    try:
        macro.build(folder, refresh=True)
    except requests.RequestException as exc:
        if getattr(exc.request, "url", None) not in (macro.SOURCES["DGS2"], macro.SOURCES["DGS10"]):
            raise
        # Keep tenors paired from one provider. The existing macro builder records
        # the fallback URLs and file hashes, and applies the same five-day delay.
        _treasury(folder / "raw", day)
        macro.build(folder, refresh=False)


def _factors(folder, day):
    from quantit.research.factor_lab import french

    mom = folder / "raw" / "mom.zip"
    if not (folder / "macro.sqlite3").exists():
        _refresh(folder, day)
    try:
        macro.features([pd.Timestamp(day)], folder)
    except ValueError:
        # An incomplete release must not permanently strand this month's cache.
        (folder / "macro.sqlite3").unlink(missing_ok=True)
        raise
    if not mom.exists():
        _save(mom, get_bytes(MOMENTUM))
        _save(mom.with_suffix(".url"), MOMENTUM.encode())
    try:
        ff = french(folder / "raw" / "ff5.zip").join(french(mom))
        months = pd.period_range(end=pd.Period(day, freq="M") - 3, periods=24, freq="M")
        if not np.isfinite(ff.reindex(months)[[*equity_data.FF, "RF"]].to_numpy()).all():
            raise ValueError("Incomplete lagged French factors")
    except Exception:
        mom.unlink(missing_ok=True)
        raise
    return ff


def _cross_section(histories, ff, day):
    import exchange_calendars as xc

    stamp = pd.Timestamp(day)
    sessions = xc.get_calendar("XNYS").sessions_in_range(
        stamp - pd.offsets.MonthBegin(30), stamp).tz_localize(None)
    ends = sessions[~sessions.to_period("M").duplicated(keep="last")]
    panel = pd.concat(histories, axis=1).reindex(sessions)
    factors, mask = equity_data._features(
        *(panel.xs(k, axis=1, level=1) for k in ("close", "open", "amount")), ends, ff)
    valid = mask.loc[stamp]
    if not valid.all():
        raise ValueError(f"Incomplete monthly stock features: {list(valid.index[~valid])[:5]}")
    return pd.DataFrame({k: x.loc[stamp] for k, x in factors.items()}).rename_axis(
        "symbol").reset_index().assign(date=stamp)


def _inputs(root, dt, *, model_root=None):
    # Pin the pool to the last eligible research cross-section in the frozen model.
    db_root = root if model_root is None else Path(model_root)
    pending = equity_data._read(db_root / "equity-v2.sqlite3",
        "SELECT symbol,date FROM pending WHERE model='blend' ORDER BY symbol", ["date"])
    if (pending.symbol.nunique() != UNIVERSE or len(pending) != UNIVERSE
            or pending.date.nunique() != 1 or dt < pending.date.iloc[0].date()):
        raise ValueError("Unexpected frozen stock universe or signal date")
    symbols = pending.symbol.tolist()
    if dt == pending.date.iloc[0].date():
        # Offline replay from archived daily inputs, never copy the saved picks.
        db = root / "equity.sqlite3"
        ff = equity_data._read(db, "SELECT * FROM factors ORDER BY month")
        ff.index = pd.PeriodIndex(ff.pop("month"), freq="M")
        hashes = equity_data._read(db, "SELECT symbol,sha256 FROM sources").set_index("symbol")

        def archived(symbol):
            _symbol(symbol)
            blob = gzip.decompress((root / "us-bars" / f"{symbol}.json.gz").read_bytes())
            if sha256(blob).hexdigest() != hashes.at[symbol, "sha256"]:
                raise ValueError(f"Archive mismatch: {symbol}")
            return _prices(blob, symbol, dt)

        histories = _batch(symbols, archived)
        context = root
    else:
        context = root / "forward" / "equity" / dt.isoformat()
        ff = _factors(context, dt)
        histories = _batch(symbols, lambda s: _quote(context, dt, s, True, True))
    return _cross_section(histories, ff, dt), context


def targets(day: str, version: str, root=macro.ROOT, *, model_root=None) -> dict[str, dict[str, float]]:
    """Rebuild all three positive target maps at one completed NYSE month-end."""
    dt, monthly = _session(day)
    if not monthly or not version:
        raise ValueError("Expected month-end and pinned model version")
    root = Path(root).resolve()
    db_root = root if model_root is None else Path(model_root)
    model, _ = equity_v2.load_frozen(day, db_root, version)
    frame, context = _inputs(root, dt, model_root=db_root)
    df, data = equity_v2.prepare(frame, context)
    scores = equity_v2.scores(model, data)
    result = {}
    for key in TRACKED:
        w = equity.target_weights(df, scores[key]).set_axis(df.symbol)
        result[key] = w[w > 0].to_dict()
    return result
