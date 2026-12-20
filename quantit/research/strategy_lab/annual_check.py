"""Exploratory expanding-window stress test of unchanged candidates. Never selects a winner."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from quantit.research import equity_data, futures_data
from . import core, equity, equity_v2, macro, vx, vx_v2


def folds(frame):
    # Index by entry year, keeping the holding interval that crosses New Year.
    use = frame.entry.ge("2020-01-01") & frame.exit.notna()
    for year, rows in frame[use].groupby(frame.entry.dt.year):
        cutoff = rows.date.min()
        train = frame[frame.mature.lt(cutoff)]
        if (train.empty or train.index.intersection(rows.index).size
                or not (rows.date.lt(rows.entry) & rows.entry.lt(rows.exit)).all()):
            raise ValueError("Invalid annual split")
        yield rows, train, dict(year=int(year), cutoff=str(cutoff.date()),
                                last=str(train.mature.max().date()), n=len(train))


def stocks(root):
    data = equity_data.load_panel(root / "equity.sqlite3")
    df, inputs = equity_v2.prepare(data, root)
    df["policy"] = inputs.policy
    years, predictions = [], []
    for rows, train, info in folds(df.assign(mature=df.exit)):
        model = equity_v2.train(train, inputs, rows.date.min())
        assert model["fit"]["through"] == info["last"]
        scores = equity_v2.scores(model, inputs.loc[rows.index])
        predictions.append(pd.DataFrame(scores))
        years.append(info)
    scores = pd.concat(predictions)
    sample = df.loc[scores.index]
    base = equity.replay(sample, 1 / sample.groupby("date").symbol.transform("size"))
    paths = {}
    for key in scores:
        p = equity.replay(sample, equity.target_weights(sample, scores[key]))
        paths[key] = p.assign(base=base.net, stressBase=base.stress)
    return paths, years


def futures(root):
    x = futures_data.load_vx(root / "futures.sqlite3")
    frame = vx_v2.features(x, root)
    years, decisions = [], []
    for rows, train, info in folds(frame):
        # Warm up each new model's five-session average, with no resets of cash or holdings.
        first = frame.index.get_loc(rows.index[0])
        block = frame.iloc[first-4:first+len(rows)]
        picks = {}
        for env, keys in [(False, ("forest", "risk")), (True, ("context",))]:
            columns = vx_v2.MARKET + (vx_v2.EXTERNAL if env else [])
            scores = vx_v2.evaluate(block, vx_v2.forest_record(train, columns))
            for key in keys:
                s = vx_v2.signals(block, scores, key).loc[rows.index]
                if s.score.isna().any():
                    raise ValueError("Missing VX warm-up period")
                picks[key] = s.position
        decisions.append(pd.DataFrame(picks))
        years.append(info)
    positions = pd.concat(decisions)
    sample = frame.loc[positions.index]
    base = vx.replay(sample, pd.Series(-1, index=sample.index))
    paths = {k: vx.replay(sample, positions[k]).assign(base=base.net, stressBase=base.stress)
             for k in positions}
    return paths, years


def build(root=macro.ROOT):
    root = Path(root).resolve()
    files = ["equity.sqlite3", "futures.sqlite3", "macro.sqlite3"]
    def hashes():
        return {f: sha256((root / f).read_bytes()).hexdigest() for f in files}
    report = {"sources": hashes()}
    ledger = []
    for kind, func, freq in [("equity", stocks, 12), ("futures", futures, 252)]:
        paths, years = func(root)
        stats = {}
        for key, p in paths.items():
            stats[key] = core.describe(p, freq)
            stats[key]["years"] = [
                dict(year=int(y), net=core.stats(df.net, freq)["total"], base=core.stats(df.base, freq)["total"])
                for y, df in p.groupby(p.entry.dt.year)]
            ledger.append(p.assign(kind=kind, model=key))
        report[kind] = dict(folds=years, stats=stats)
    if hashes() != report["sources"]:
        raise ValueError("Inputs changed during annual audit")
    with TemporaryDirectory(dir=root) as wd:
        dest = Path(wd)
        pd.concat(ledger, ignore_index=True).to_csv(dest / "annual-check.csv", index=False)
        (dest / "annual-check.json").write_text(json.dumps(report, allow_nan=False, indent=2))
        for file in dest.iterdir():
            file.replace(root / file.name)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=macro.ROOT)
    report = build(parser.parse_args().root)
    for kind in ("equity", "futures"):
        for key, stats in report[kind]["stats"].items():
            print(kind, key, {k:round(stats[k], 4) for k in ("annual", "base", "stress", "drawdown", "trimmed")})
