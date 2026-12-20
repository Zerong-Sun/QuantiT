"""Monthly US stock features. Decision, trade, and label maturities are distinct."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
import pandas as pd
import requests

DEFAULT_DB = Path.home() / ".quantit/strategy-lab/equity.sqlite3"
SOURCE = Path.home() / ".quantit/research/factor_lab/validation"
URL = "https://query1.finance.yahoo.com/v8/finance/chart/{}?interval=1d&range=20y"


def _archive(folder: Path, symbol: str) -> None:
    target = folder / f"{symbol}.json.gz"
    if target.exists():
        return
    url = URL.format(symbol.replace(".", "-"))
    time.sleep(0.35)
    r = requests.get(url, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    doc = r.json()["chart"]["result"][0]
    if doc["meta"]["symbol"] != symbol.replace(".", "-") or not doc["timestamp"]:
        raise ValueError(f"Unexpected response for {symbol}")
    with NamedTemporaryFile(dir=folder, delete=False) as tmp:
        tmp.write(gzip.compress(r.content, mtime=0))
    Path(tmp.name).replace(target)


def download(folder: Path) -> None:
    from scripts.audit_us_membership import download as cache_file
    from scripts.expand_us_research import fetch, groups

    folder.mkdir(parents=True, exist_ok=True)
    (SOURCE / "next_us").mkdir(parents=True, exist_ok=True)
    for name in ("F-F_Research_Data_5_Factors_2x3", "F-F_Momentum_Factor"):
        cache_file(
            SOURCE.parent / f"{name}.zip",
            f"https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/{name}_CSV.zip",
        )
    # The existing loader handles symbol-specific archives in us_prior_quotes.
    for symbol in ACQUIRED:
        if error := fetch(symbol):
            raise ValueError(f"Missing cash-event history: {error}")
    symbols = sorted(set(groups()) - ACQUIRED.keys() - UNAVAILABLE)
    with ThreadPoolExecutor(max_workers=3) as pool:
        failures = []
        jobs = {s: pool.submit(_archive, folder, s) for s in symbols}
        for symbol, job in jobs.items():
            if error := job.exception():
                failures.append((symbol, str(error)))
        if failures:
            raise ValueError(f"Failed to fetch {len(failures)} stocks: {failures[:3]}")


# Cash consideration per share. Sources and limitations in research/EQUITY_DATA.md.
ACQUIRED = {
    "TIF": ("2021-01-07", 131.50, "Consumer Discretionary"),
    "VAR": ("2021-04-15", 177.50, "Health Care"),
    "CERN": ("2022-06-08", 95.00, "Health Care"),
    "CTXS": ("2022-09-30", 104.00, "Information Technology"),
    "TWTR": ("2022-10-27", 54.20, "Communication Services"),
    "NLSN": ("2022-10-11", 28.00, "Industrials"),
    "ATVI": ("2023-10-13", 95.00, "Communication Services"),
    "CTLT": ("2024-12-18", 63.50, "Health Care"),
    "JNPR": ("2025-07-02", 40.00, "Information Technology"),
    "K": ("2025-12-11", 83.50, "Consumer Staples"),
}

FF = {
    "Mkt-RF": "beta_market",
    "SMB": "beta_size",
    "HML": "beta_value",
    "RMW": "beta_profit",
    "CMA": "beta_invest",
    "Mom": "beta_mom",
}
LABELS = {
    "mom12": "12 个月跳月动量",
    "mom6": "6 个月跳月动量",
    "high52": "距 52 周高点",
    "up_days": "半年上涨日占比",
    "intraday": "季度日内收益",
    "overnight": "季度隔夜收益",
    "risk": "季度日波动",
    "downside": "季度下行风险",
    "max_day": "月内最大单日涨幅",
    "dollar_volume": "月成交额中位数对数",
    "amount_ratio": "短长成交额比",
    "illiquidity": "Amihud 非流动性",
    "beta_market": "市场暴露",
    "beta_size": "规模暴露",
    "beta_value": "价值暴露",
    "beta_profit": "盈利暴露",
    "beta_invest": "投资暴露",
    "beta_mom": "动量暴露",
    "residual": "六因子残差强度",
}
FEATURES = list(LABELS)


def _yahoo(payload: bytes, symbol: str) -> pd.DataFrame:
    doc = json.loads(payload)["chart"]["result"][0]
    meta = doc["meta"]
    if meta["symbol"] != symbol.replace(".", "-") or meta["currency"] != "USD":
        raise ValueError(f"Wrong ticker or currency for {symbol}")
    dates = pd.to_datetime(np.asarray(doc["timestamp"], dtype="int64"), unit="s", utc=True)
    dates = dates.tz_convert("America/New_York").tz_localize(None).normalize()
    if not dates.is_monotonic_increasing or not dates.is_unique:
        raise ValueError(f"Duplicate or unordered bars for {symbol}")
    raw = pd.DataFrame(doc["indicators"]["quote"][0], index=dates)
    price = pd.Series(doc["indicators"]["adjclose"][0]["adjclose"], index=dates)
    opened = raw.open * price / raw.close
    return pd.DataFrame({"open": opened, "close": price, "amount": raw.volume * raw.close})


def _cash_bars(source: Path, symbol: str) -> tuple[pd.DataFrame, float, str]:
    from quantit.research.us_returns import reinvest
    from scripts.expand_us_research import adjusted_input

    folder = source / ("next_us" if symbol == "CTLT" else "us_prior_quotes")
    file = folder / f"{symbol}.parquet"
    actions = source / "next_us" / f"actions_{symbol}.json"
    steps = json.loads(actions.read_text())
    bars = reinvest(adjusted_input(pd.read_parquet(file), steps), steps)
    when, price, _ = ACQUIRED[symbol]
    last = bars.iloc[-1]
    if not (
        0 <= (pd.Timestamp(when) - bars.index[-1]).days <= 6
        and abs(last.raw_close / price - 1) < 0.05
    ):
        raise ValueError(f"Unverified terminal quote for {symbol}")
    cash = last.close * price / last.raw_close
    digest = hashlib.sha256(file.read_bytes() + actions.read_bytes()).hexdigest()
    return bars[["open", "close"]].assign(amount=bars.volume * bars.raw_close), cash, digest


def _exposures(monthly, ff):
    """24 observations ending at t-3. Estimate all complete symbols in one OLS."""
    ff = ff.reindex(monthly.index.to_period("M"))
    excess = monthly.to_numpy() - ff[["RF"]].to_numpy()
    design = ff[list(FF)].assign(intercept=1.0).to_numpy()
    betas = np.full((*monthly.shape, len(FF) + 1), np.nan)
    for t in range(26, len(monthly)):
        x, y = design[t - 26 : t - 2], excess[t - 26 : t - 2]
        valid = np.isfinite(y).all(axis=0)
        if not valid.any() or not np.isfinite(x).all():
            continue
        y = y[:, valid]
        coef, _, rank, _ = np.linalg.lstsq(x, y, rcond=None)
        if rank != x.shape[1]:
            continue
        resid = (y - x @ coef)[-6:]
        std = resid.std(axis=0, ddof=1)
        strength = resid.mean(axis=0) / np.where(std > 1e-10, std, np.nan)
        betas[t, valid, :-1] = coef[:-1].T
        betas[t, valid, -1] = strength
    return {
        key: pd.DataFrame(betas[:, :, j], index=monthly.index, columns=monthly.columns)
        for j, key in enumerate([*FF.values(), "residual"])
    }


def _features(close, opened, amount, ends, ff):
    """Signal rows include only trailing information through each session close."""
    daily = close.pct_change(fill_method=None)
    month = close.loc[ends]
    recent = daily.rolling(63, min_periods=60)
    median = amount.rolling(21, min_periods=20).median().loc[ends]
    valid = (median >= 2e6) & (amount.loc[ends] > 0) & month.notna()
    factors = {
        "mom12": month.shift() / month.shift(12) - 1,
        "mom6": month.shift() / month.shift(6) - 1,
        "high52": month / close.rolling(252, min_periods=240).max().loc[ends],
        "up_days": daily.gt(0).where(daily.notna()).rolling(126, min_periods=120).mean().loc[ends],
        "intraday": np.log(close / opened).rolling(63, min_periods=60).sum().loc[ends],
        "overnight": np.log(opened / close.shift()).rolling(63, min_periods=60).sum().loc[ends],
        "risk": recent.std().loc[ends],
        "downside": np.sqrt(
            daily.clip(upper=0).pow(2).rolling(63, min_periods=60).mean().loc[ends]
        ),
        "max_day": daily.rolling(21, min_periods=20).max().loc[ends],
        "dollar_volume": np.log(median.where(median > 0)),
        "amount_ratio": median / amount.rolling(126, min_periods=120).median().loc[ends],
        "illiquidity": (daily.abs() * 1e6 / amount.where(amount > 0))
        .rolling(63, min_periods=60)
        .mean()
        .loc[ends],
        **_exposures(month.pct_change(fill_method=None), ff),
    }
    for matrix in factors.values():
        valid &= np.isfinite(matrix)
    return factors, valid


# Unusable in the fixed 2026-12 data vintage. Never remove only the month of a loss.
UNAVAILABLE = {"CMA", "AVB", "EQR", "QRVO", "DHR", "AES", "TECH"}


def _read_bars(folder, source, sectors):
    records, data, cash = [], {}, {}
    for symbol in sorted(set(sectors) - UNAVAILABLE):
        if symbol in ACQUIRED:
            frame, cash[symbol], digest = _cash_bars(source, symbol)
            if symbol == "CERN":
                # Before the 2013 split the vendor applied the split twice.
                frame = frame.loc["2013-07-01":]
            vendor = "Sina"
        else:
            raw = gzip.decompress((folder / f"{symbol}.json.gz").read_bytes())
            frame = _yahoo(raw, symbol)
            digest = hashlib.sha256(raw).hexdigest()
            vendor = "Yahoo"
            if frame.index[-1] < pd.Timestamp("2026-12-01"):
                raise ValueError(f"Short archive for {symbol}")
        frame = frame.loc["2011-01-01":"2026-12-01"]
        if frame.empty or (frame[["open", "close"]] <= 0).any().any() or (frame.amount < 0).any():
            raise ValueError(f"Invalid price or turnover for {symbol}")
        records.append(
            {
                "symbol": symbol,
                "source": vendor,
                "sha256": digest,
                "rows": len(frame),
                "start": frame.index[0],
                "end": frame.index[-1],
            }
        )
        data[symbol] = frame
    return pd.concat(data, axis=1).sort_index(), cash, pd.DataFrame(records)


def _membership(history, dates, symbols):
    snapshots = {pd.Timestamp(d): names for d, names in history}
    known = pd.Series(list(snapshots), index=list(snapshots)).reindex(dates, method="ffill")
    if known.isna().any() or dates.max() > pd.Timestamp("2026-11-30"):
        raise ValueError("Outside audited membership coverage")
    eligible = pd.DataFrame(False, index=dates, columns=symbols)
    audit = []
    for day, observed in known.items():
        members = snapshots[observed]
        for member in sorted(members):
            symbol = {"FB": "META", "SQ": "XYZ", "UTX": "RTX"}.get(member, member)
            mapped = symbol in symbols and not (
                symbol == "DELL" and day < pd.Timestamp("2018-12-28")
            )
            if mapped:
                eligible.at[day, symbol] = True
            audit.append((day, observed, member, symbol if mapped else None))
    return eligible, pd.DataFrame(audit, columns=["date", "observed", "member", "symbol"])


def _labels(panel, opened, first, cash):
    """Fail on *any* missing eligible entry/exit. Never select with the future label."""
    frame = panel.copy()
    months = pd.PeriodIndex(frame.date, freq="M")
    frame["entry"] = first.reindex(months + 1).to_numpy()
    frame["exit"] = first.reindex(months + 2).to_numpy()

    def prices(dates):
        rows = opened.index.get_indexer(dates)
        cols = opened.columns.get_indexer(frame.symbol)
        if (cols < 0).any():
            raise ValueError("Unknown ticker")
        return np.where(rows >= 0, opened.to_numpy()[rows, cols], np.nan)

    start, finish = prices(frame.entry), prices(frame.exit)
    frame["cash_exit"] = False
    for symbol, value in cash.items():
        when = pd.Timestamp(ACQUIRED[symbol][0])
        mask = (frame.symbol == symbol) & (frame.entry <= when) & (frame.exit > when)
        finish[mask.to_numpy()] = value
        frame.loc[mask, "cash_exit"] = True
    if not ((frame.date < frame.entry) & (frame.entry < frame.exit)).all():
        raise ValueError("Incomplete calendar")
    if (~np.isfinite(start) | (start <= 0)).any():
        raise ValueError("Unpriced entry")
    pending = frame.exit > opened.index[-1]
    if ((~np.isfinite(finish) | (finish <= 0)) & ~pending).any():
        raise ValueError("Unpriced exit")
    frame["ret"] = finish / start - 1
    frame.loc[pending, "ret"] = np.nan
    return frame.assign(entry_mark=start, exit_mark=finish)


def _assemble(bars, sectors, cash, history, ff):
    import exchange_calendars as xc

    calendar = xc.get_calendar("XNYS")
    sessions = calendar.sessions_in_range("2011-01-01", "2027-01-08").tz_localize(None)
    months = pd.Series(sessions, index=sessions.to_period("M"))
    first = months.groupby(level=0).first()
    ends = pd.DatetimeIndex(months.groupby(level=0).last().loc[:"2026-11"])
    bars = bars.reindex(sessions[sessions <= "2026-12-01"])
    opened, close, amount = (bars.xs(k, axis=1, level=1) for k in ["open", "close", "amount"])
    factors, mask = _features(close, opened, amount, ends, ff)
    signals = ends[ends >= "2014-01-01"]
    members, universe = _membership(history, signals, close.columns)
    active = mask.loc[signals] & members
    if active.sum(axis=1).min() < 200:
        raise ValueError("Insufficient coverage in at least one month")
    i, j = np.nonzero(active.to_numpy())
    panel = pd.DataFrame({"date": signals[i], "symbol": close.columns[j]})
    panel["sector"] = panel.symbol.map(sectors)
    for key, x in factors.items():
        panel[key] = x.loc[signals].to_numpy()[i, j]
    panel = _labels(panel, opened, first, cash)
    return panel, universe


def _save(path, tables):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        staging = Path(tmp.name)
    try:
        with closing(sqlite3.connect(staging)) as db:
            for table, frame in tables.items():
                frame.to_sql(table, db, index=False)
            db.execute("CREATE UNIQUE INDEX month_ticker ON panel(date, symbol)")
            db.execute("CREATE UNIQUE INDEX month_member ON membership(date, member)")
            if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise ValueError("Invalid SQLite snapshot")
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


def build(path=DEFAULT_DB, *, fetch=False):
    from quantit.research.factor_lab import french
    from scripts.audit_us_membership import load_history
    from scripts.expand_us_research import groups

    path = Path(path)
    folder = path.parent / "us-bars"
    if fetch:
        SOURCE.mkdir(parents=True, exist_ok=True)
    history = load_history(SOURCE, offline=not fetch)
    if fetch:
        download(folder)
    sectors = {**groups(), **{s: row[2] for s, row in ACQUIRED.items()}}
    daily, cash, sources = _read_bars(folder, SOURCE, sectors)
    ff = french(SOURCE.parent / "F-F_Research_Data_5_Factors_2x3.zip").join(
        french(SOURCE.parent / "F-F_Momentum_Factor.zip")
    )
    panel, universe = _assemble(daily, sectors, cash, history, ff)
    ff = ff.loc["2011":"2026-10"].copy()
    ff.index = ff.index.astype(str)
    exits = pd.DataFrame.from_dict(
        ACQUIRED, orient="index", columns=["effective", "cash", "sector"]
    )
    _save(
        path,
        {
            "panel": panel,
            "membership": universe,
            "sources": sources,
            "factors": ff.rename_axis("month").reset_index(),
            "acquisitions": exits.rename_axis("symbol").reset_index(),
        },
    )
    return summary(path)


def _read(path, sql, dates=None):
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        return pd.read_sql_query(sql, conn, parse_dates=dates)


def _panel(path, clause):
    columns = ", ".join(["date", "entry", "exit", "symbol", "sector", "ret", *FEATURES])
    return _read(
        path,
        f"SELECT {columns} FROM panel WHERE {clause} ORDER BY date,symbol",
        ["date", "entry", "exit"],
    )


def load_panel(path=DEFAULT_DB):
    return _panel(path, "ret IS NOT NULL")


def load_latest(path=DEFAULT_DB):
    return _panel(path, "date = (SELECT max(date) FROM panel) AND ret IS NULL")


def cross_check(path=DEFAULT_DB):
    """Compare Yahoo entry-to-exit labels to the previous Sina panel, without editing either."""
    from quantit.research.us_returns import adjusted

    prior = SOURCE / "next_us" / "panel"
    panel = load_panel(path)
    compare = panel[~panel.symbol.isin(ACQUIRED)][["symbol", "entry", "exit", "ret"]].copy()
    compare["sina"] = np.nan
    for symbol, part in compare.groupby("symbol"):
        source = prior / f"us_{symbol}.parquet"
        if not source.exists():
            continue
        opened = adjusted(prior, symbol, pd.read_parquet(source)).open
        buy = opened.reindex(part.entry).to_numpy()
        sell = opened.reindex(part.exit).to_numpy()
        compare.loc[part.index, "sina"] = sell / buy - 1
    compare["gap"] = (compare.ret - compare.sina).abs()
    gap = compare.gap.dropna()
    if gap.empty:
        raise ValueError(f"No matching Sina history in {prior}")
    output = Path(path).with_suffix(".differences.csv")
    with NamedTemporaryFile("w", dir=output.parent, delete=False) as tmp:
        compare[compare.gap >= 0.01].sort_values(["entry", "symbol"]).to_csv(tmp, index=False)
    Path(tmp.name).replace(output)
    return {
        "pairs": len(gap),
        "below_1pp": int((gap < 0.01).sum()),
        "at_least_10pp": int((gap >= 0.1).sum()),
        "differences": str(output),
    }


def summary(path=DEFAULT_DB):
    return _read(
        path,
        """
        WITH months AS (
            SELECT date, count(*) AS n FROM panel WHERE ret IS NOT NULL GROUP BY date
        )
        SELECT date(min(date)) AS start, date(max(date)) AS end, count(*) AS months,
            sum(n) AS rows, min(n) AS min_stocks, max(n) AS max_stocks,
            (SELECT date(max(date)) FROM panel) AS latest,
            (SELECT count(DISTINCT symbol) FROM panel WHERE ret IS NOT NULL) AS symbols,
            (SELECT sum(cash_exit) FROM panel WHERE ret IS NOT NULL) AS cash_exits,
            1.0 * sum(n) / (SELECT count(*) FROM membership JOIN months USING (date)) AS coverage
        FROM months
    """,
    ).to_dict("records")[0] | {"features": len(FEATURES)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="Cache missing daily price files")
    parser.add_argument(
        "--cross-check", action="store_true", help="Only audit against legacy Sina data"
    )
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    args = parser.parse_args()
    result = cross_check(args.db) if args.cross_check else build(args.db, fetch=args.fetch)
    print(json.dumps(result, ensure_ascii=False, indent=2))
