"""Supplementary close-to-close risk of monthly portfolios. Does not change selection."""
from __future__ import annotations

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from quantit.research import equity_data
from . import macro
from .audit import check
from .round3_audit import DATES, STAGES, stage_rows


def replay(weights, prices, opens, panel, expected, cash):
    """Hold fixed share quantities until next open. Convert known acquisitions into cash."""
    nav, previous = 1., pd.Series(dtype=float)
    result = []
    for i, (day, group) in enumerate(panel.groupby("date", sort=True)):
        position = weights.loc[day].dropna()
        position = position[position > 0]
        check(position.sum(), 1.)
        cohort = group.set_index("symbol").loc[position.index]
        start, end = cohort.entry.iloc[0], cohort.exit.iloc[0]
        check(cohort.entry_mark, opens.loc[start, position.index])
        shares = position / cohort.entry_mark
        turnover = (position.sub(previous, fill_value=0)).abs().sum()
        invest = nav * (1 - .001*turnover)
        daily = prices.loc[(prices.index >= start) & (prices.index < end), position.index].copy()
        for symbol in cohort.index[cohort.cash_exit.eq(1)]:
            when = pd.Timestamp(equity_data.ACQUIRED[symbol][0])
            if not start <= when < end:
                raise ValueError("Unexpected acquisition date")
            daily.loc[daily.index >= when, symbol] = cash[symbol]
        if daily.empty or daily.index[0] != start or daily.isna().any().any() or daily.le(0).any().any():
            missing = daily.columns[daily.isna().any()].tolist()
            raise ValueError(f"Missing daily close {start}: {missing}")
        result.append(daily.mul(shares).sum(axis=1)*invest)
        exit_value = shares * cohort.exit_mark
        previous = exit_value / exit_value.sum()
        nav = invest * exit_value.sum() * (.999 if i == len(weights)-1 else 1.)
        check(nav, expected.loc[day])
    # Include the opening balance and the last liquidation at the following opening auction.
    path = pd.concat(result)
    path.loc[end] = nav
    if not path.index.is_unique or not path.index.is_monotonic_increasing:
        raise ValueError("Non-monotone daily marks")
    return path


def risk(nav):
    underwater = nav / nav.cummax().clip(lower=1.) - 1.
    trough = underwater.idxmin()
    peak = nav.loc[:trough].idxmax() if nav.loc[:trough].max() > 1 else None
    return dict(drawdown=float(underwater.min()), trough=str(trough.date()),
                peak=str(peak.date()) if peak is not None else "opening", observations=len(nav))


def build(root=macro.ROOT):
    import exchange_calendars as xc

    root = Path(root).expanduser().resolve()
    folder = root / "round3/equity"
    with closing(sqlite3.connect((root / "equity.sqlite3").as_uri()+"?mode=ro", uri=True)) as db:
        sources = pd.read_sql("SELECT symbol,sha256 FROM sources", db).set_index("symbol")
        panel = pd.read_sql("SELECT * FROM panel WHERE ret IS NOT NULL ORDER BY date,symbol", db, parse_dates=DATES)
    bars, cash, manifest = equity_data._read_bars(root/"us-bars", equity_data.SOURCE, sources.index)
    if not manifest.set_index("symbol").sha256.sort_index().equals(sources.sha256.sort_index()):
        raise ValueError("Unrecognized raw prices")
    sessions = xc.get_calendar("XNYS").sessions_in_range("2020-01-01", panel.exit.max()).tz_localize(None)
    close = bars.xs("close", axis=1, level=1).reindex(sessions)
    opens = bars.xs("open", axis=1, level=1).reindex(sessions)
    weights = pd.read_csv(folder / "weights.csv.gz", parse_dates=["date"], keep_default_na=False)
    ledger = pd.read_csv(folder / "ledger.csv", parse_dates=DATES)
    report = json.loads((folder / "study.json").read_bytes())
    results = {"version": report["version"]}
    snapshots = []
    for stage in STAGES:
        sample = stage_rows(panel, stage)
        held = weights[weights.stage == stage]
        block = ledger[ledger.stage == stage].set_index("date")
        names = sample.pivot(index="date", columns="symbol", values="ret").notna()
        portfolios = {"equal": names.div(names.sum(axis=1), axis=0)}
        for model, w in held.groupby("model"):
            portfolios[model] = w.pivot(index="date", columns="symbol", values="weight")
        paths = {}
        for key, positions in portfolios.items():
            model = key if key != "equal" else report["winner"]
            ret = block.loc[block.model == model, "base" if key == "equal" else "net"]
            paths[key] = replay(positions, close, opens, sample, (1+ret).cumprod(), cash)
        results[stage] = {k: risk(series) for k, series in paths.items()}
        snapshots.append(pd.DataFrame(paths).assign(stage=stage))
    with TemporaryDirectory(dir=folder) as tmp:
        path = Path(tmp)
        (path/"daily-risk.json").write_text(json.dumps(results, indent=2))
        pd.concat(snapshots).to_csv(path/"daily-risk.csv", index_label="date")
        for f in path.iterdir():
            f.replace(folder/f.name)
    return results


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, default=macro.ROOT)
    print(build(cli.parse_args().root))
