"""Frozen third-round stock allocations and audited daily prices for sizing experiments."""
from __future__ import annotations

import gzip
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from quantit.research import equity_data
from .audit import check
from .round3_audit import DATES, STAGES, StockAudit

# Pin the original reproduction manifest, including both monthly CSVs and the
# source database hash inside study.json. The daily audit was produced later.
VERSION = "5b9f819337218b8e"
MANIFEST = "371e97a1215a931057ef438d30b5f7555cb7dad1a102aedf2bdba0b4b2122b66"
DAILY = "6927432ab9f38ce0ad5e3e6f9cde0aa5308e9d58875ad12ff773954d96511aae"


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


def _verify(path, expected):
    if _digest(path) != expected:
        raise ValueError(f"Changed frozen stock input: {path.name}")


def _frozen(root):
    folder = root / "round3/equity"
    _verify(folder / "reproduced.json", MANIFEST)
    reproduced = json.loads((folder / "reproduced.json").read_bytes())
    hashes = {name: reproduced[name] for name in ("study.json", "ledger.csv", "weights.csv.gz")}
    hashes["daily-risk.csv"] = DAILY
    for name, expected in hashes.items():
        _verify(folder / name, expected)
    report = json.loads((folder / "study.json").read_bytes())
    if report["version"] != VERSION or report["winner"] != "peers":
        raise ValueError("Third-round winner changed")
    hashes["equity.sqlite3"] = report["sources"]["equity.sqlite3"]
    _verify(root / "equity.sqlite3", hashes["equity.sqlite3"])

    original = StockAudit(root, folder, set(report["models"]))
    weights = original.weights.loc[original.weights.model == "peers"]
    ledger = pd.read_csv(folder / "ledger.csv", parse_dates=DATES)
    ledger = ledger[ledger.model == "peers"].reset_index(drop=True)
    daily = pd.read_csv(folder / "daily-risk.csv", parse_dates=["date"])
    for stage in STAGES:
        path = ledger[ledger.stage == stage].reset_index(drop=True)
        original.verify(path, stage, "peers", "candidate")
    weights = weights.merge(ledger[["stage", *DATES]], how="left", on=["stage", "date"],
                            validate="many_to_one")
    weights = weights[["stage", *DATES, "symbol", "weight"]]
    if weights.isna().any().any() or (weights.weight <= 0).any():
        raise ValueError("Incomplete frozen allocation")
    return weights, ledger, daily, hashes


def _yahoo(root, expected, sessions):
    """Cache only decoding. Re-hash the underlying archives on every run."""
    cache = root / "round4/prices"
    key = sha256(Path(equity_data.__file__).read_bytes() + expected.to_csv().encode()
                 + sessions.asi8.tobytes()).hexdigest()
    target = cache / f"{key}.parquet"
    digest = target.with_suffix(".sha256")
    folder = root / "us-bars"
    if target.exists() and digest.exists():
        _verify(target, digest.read_text())
        for symbol, value in expected.items():
            raw = gzip.decompress((folder / f"{symbol}.json.gz").read_bytes())
            if sha256(raw).hexdigest() != value:
                raise ValueError(f"Changed daily archive: {symbol}")
        return pd.read_parquet(target)
    data, _, sources = equity_data._read_bars(folder, equity_data.SOURCE, expected.index)
    _compare_manifest(sources, expected)
    data = data.reindex(sessions)
    cache.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=cache) as tmp:
        path = Path(tmp) / target.name
        path_hash = path.with_suffix(".sha256")
        data.to_parquet(path)
        path_hash.write_text(_digest(path))
        path.replace(target)
        path_hash.replace(digest)
    return data


def _compare_manifest(manifest, expected):
    if not manifest.set_index("symbol").sha256.sort_index().equals(expected.sort_index()):
        raise ValueError("Changed daily archive manifest")


def _prices(root, sessions, symbols):
    sources = equity_data._read(root / "equity.sqlite3",
        "SELECT symbol, source, sha256 FROM sources ORDER BY symbol").set_index("symbol")
    archived = sources.index.isin(equity_data.ACQUIRED)
    yahoo = _yahoo(root, sources.loc[~archived, "sha256"], sessions)
    acquired, cash, manifest = equity_data._read_bars(
        root / "us-bars", equity_data.SOURCE, sources.index[archived])
    _compare_manifest(manifest, sources.loc[archived, "sha256"])
    bars = pd.concat([yahoo, acquired.reindex(sessions)], axis=1)
    marks = [bars.xs(field, axis=1, level=1).loc[:, symbols].copy()
             for field in ("open", "close", "amount")]
    if not bars.index.equals(sessions) or set(bars.columns.get_level_values(0)) != set(sources.index):
        raise ValueError("Unaligned price cache")
    return *marks, cash, sources.source.value_counts().to_dict()


def _cash_marks(weights, opens, closes, cash):
    """A holding becomes a fixed cash claim on the effective date, until its exit."""
    events = []
    for row in weights[weights.symbol.isin(cash)].itertuples():
        when = pd.Timestamp(equity_data.ACQUIRED[row.symbol][0])
        if row.entry >= when:
            raise ValueError(f"Cannot buy acquired stock: {row.symbol}")
        if when > row.exit:
            continue
        value = float(cash[row.symbol])
        for frame in (opens, closes):
            frame.loc[when:row.exit, row.symbol] = value
        events.append(dict(stage=row.stage, symbol=row.symbol, effective=str(when.date()),
                           exit=str(row.exit.date()), cash_mark=value))
    return events


def _calendar(path, marks, sessions):
    """Require next month's first opening and the prior session's closing signal."""
    active = sessions[(sessions >= path.entry.iloc[0]) & (sessions <= path.exit.iloc[-1])]
    if not pd.DatetimeIndex(marks.date).equals(active):
        raise ValueError("Incomplete daily valuation calendar")
    first = active[~active.to_period("M").duplicated()]
    if (not pd.DatetimeIndex(path.entry).equals(first[:-1])
            or not pd.DatetimeIndex(path.exit).equals(first[1:])):
        raise ValueError("Non-consecutive monthly holdings")
    before = sessions.get_indexer(first[:-1]) - 1
    if ((before < 0).any() or not pd.DatetimeIndex(path.date).equals(sessions[before])
            or (first[:-1].to_period("M") != sessions[before].to_period("M") + 1).any()):
        raise ValueError("Incorrect month-end signal calendar")


def _reconcile(weights, ledger, daily, opens, closes, amount, events):
    """Rebuild the third-round full-investment prices, fees, turnover and daily NAV."""
    sessions = opens.index
    if (not sessions.is_monotonic_increasing or not sessions.is_unique
            or not opens.columns.is_unique or any(
                not frame.index.equals(sessions) or not frame.columns.equals(opens.columns)
                for frame in (closes, amount))):
        raise ValueError("Inconsistent price grid")
    cash_start = {e["symbol"]: pd.Timestamp(e["effective"]) for e in events}
    o, c, a = (frame.to_numpy() for frame in (opens, closes, amount))
    zero_volume, stages = [], {}
    for stage in STAGES:
        path = ledger[ledger.stage == stage]
        marks = daily[daily.stage == stage]
        _calendar(path, marks, sessions)
        prior = np.zeros(len(opens.columns))
        nav, values, nopen, nclose = 1., [], 0, 0
        for i, row in enumerate(path.itertuples()):
            cohort = weights[(weights.stage == stage) & (weights.date == row.date)]
            start, end = sessions.get_indexer([row.entry, row.exit])
            codes = opens.columns.get_indexer(cohort.symbol)
            if (codes < 0).any() or len(codes) != row.names or len(set(codes)) != len(codes):
                raise ValueError("Missing or duplicated stock in monthly allocation")
            w = cohort.weight.to_numpy()
            check(w.sum(), 1.)
            op, cl = o[start:end+1, codes], c[start:end, codes]
            for matrix in (op, cl):
                if not np.isfinite(matrix).all() or (matrix <= 0).any():
                    raise ValueError(f"Unpriced holding for {row.date}")
            nopen += op.size
            nclose += cl.size
            volume = a[start:end+1, codes]
            for r, col in np.argwhere(~np.isfinite(volume) | (volume <= 0)):
                day, symbol = sessions[start+r], opens.columns[codes[col]]
                if symbol in cash_start and day >= cash_start[symbol]:
                    continue
                if volume[r, col] != 0 or not 0 < r < end-start:
                    raise ValueError(f"Invalid trading volume for {symbol} on {day}")
                zero_volume.append(dict(stage=stage, date=str(day.date()), symbol=symbol))
            target = np.zeros_like(prior)
            target[codes] = w
            traded = np.abs(target - prior).sum()
            terminal = int(i == len(path)-1)
            check(traded + terminal, row.turnover)
            shares = w / op[0]
            final = shares * op[-1]
            check(final.sum() - 1., row.gross)
            prior.fill(0.)
            prior[codes] = final / final.sum()
            invested = nav * (1. - .001 * traded)
            values.extend(invested * (cl * shares).sum(axis=1))
            exit_nav = invested * final.sum() * (1. - .001 * terminal)
            check(exit_nav / nav - 1., row.net)
            nav = exit_nav
        values.append(nav)
        check(values, marks.peers)
        stages[stage] = dict(entry=str(path.entry.iloc[0].date()), exit=str(path.exit.iloc[-1].date()),
                             months=len(path), sessions=len(values), open_marks=nopen,
                             close_marks=nclose, max_nav_error=float(np.abs(marks.peers - values).max()))
    return stages, zero_volume


def load_inputs(root: Path):
    """Return peers allocations, XNYS adjusted opens/closes, and provenance.

    NaNs are allowed outside the held intervals only. An acquisition mark is
    cash, not a tradable security. Check zero_volume before intramonth trades.
    """
    import exchange_calendars as xc

    root = Path(root).expanduser().resolve()
    weights, ledger, daily, hashes = _frozen(root)
    sessions = xc.get_calendar("XNYS").sessions_in_range(
        weights.date.min(), weights.exit.max()).tz_localize(None)
    symbols = sorted(weights.symbol.unique())
    opens, closes, amount, cash, vendors = _prices(root, sessions, symbols)
    events = _cash_marks(weights, opens, closes, cash)
    stages, zero_volume = _reconcile(weights, ledger, daily, opens, closes, amount, events)
    metadata = dict(version=VERSION, model="peers", hashes=hashes, sources=vendors,
                    stages=stages, positions=len(weights), symbols=len(symbols), calendar="XNYS",
                    cash_exits=events, zero_volume=zero_volume,
                    note="历史成分覆盖有限，存在幸存者偏差与复权修订风险。现金收购按生效日转为固定现金价值。"
                         "零成交额报价仅用于估值。复核区间在前轮已被观察。")
    return weights, opens, closes, metadata
