"""Build the historical fifth-round report and local research database. No trading I/O."""
from __future__ import annotations

import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from . import macro, system_budget as budget, system_signals as sig, system_events as events


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def gates(stages, proxy):
    a, b = stages["validation"], stages["test"]
    v, t = a["metrics"]["budget"], b["metrics"]["budget"]
    keep = [z["metrics"]["budget"]["annual"]/z["metrics"]["full"]["annual"] for z in (a, b)]
    risk = proxy["restore"]["drawdown"]
    def check(title, ok, detail):
        return dict(title=title, passed=bool(ok), detail=detail)
    return [
        check("两段日线回撤不超过 20%", min(v["drawdown"], t["drawdown"]) >= -.2,
              f'{v["drawdown"]:.2%} 和 {t["drawdown"]:.2%}'),
        check("两段各保留满仓年化的 85%", min(keep) >= .85, f'{keep[0]:.2%} 和 {keep[1]:.2%}'),
        check("复核超过同池等权", t["annual"] > b["equal"], f'{t["annual"]:.2%} 对 {b["equal"]:.2%}'),
        check("双倍费用仍超过同池等权", t["stressAnnual"] > b["doubleEqual"],
              f'{t["stressAnnual"]:.2%} 对 {b["doubleEqual"]:.2%}'),
        check("仓位信号晚一天仍守住 20%", min(v["delayDrawdown"], t["delayDrawdown"]) >= -.2,
              f'{v["delayDrawdown"]:.2%} 和 {t["delayDrawdown"]:.2%}'),
        check("早期 SPY 压力期回撤不超过 20%", risk >= -.2, f'{risk:.2%}'),
        *[check(name+"概率误差低于价格对照", b["scores"][key]["brier"] < b["scores"][key]["base"],
                f'{b["scores"][key]["brier"]:.4f} 对 {b["scores"][key]["base"]:.4f}')
          for name, key in [("预警", "alarm"), ("恢复", "rebound")]]
    ]


def verify(report, tables):
    ledger = tables["ledger"]
    if (len(ledger) != 10314 or len(tables["weights"]) != 7536 or len(tables["early"]) != 12512
            or ledger.duplicated(["model", "date"]).any() or not (ledger.signal < ledger.date).all()
            or not ledger.exposure.between(0, 1).all() or not (ledger.cash >= 0).all()
            or not np.isfinite(ledger.select_dtypes("number")).all().all()):
        raise ValueError("Incomplete portfolio ledger")
    for (stage, model), path in ledger.groupby(["stage", "model"]):
        study = report["stages"][stage]
        nav = np.cumprod(1+path.ret.to_numpy())
        dd = nav/np.maximum.accumulate(np.r_[1., nav])[1:]-1
        np.testing.assert_allclose(nav, [p[model] for p in study["daily"]], atol=1e-9, rtol=0)
        np.testing.assert_allclose(dd.min(), study["metrics"][model]["drawdown"], atol=1e-10)
        if path.iloc[-1].exposure or not path.date.is_monotonic_increasing:
            raise ValueError("Incorrect terminal liquidation or chronology")
    training = tables["forecasts"]
    if ((training.date-training.cpDate).dt.days < 5).any():
        raise ValueError("Credit release leak")
    for group in report["folds"].values():
        for fold in group:
            if not fold["last"] < str(fold["year"])+"-01-01" <= fold["first"]:
                raise ValueError("Label maturity leak")
    if len(report["events"]["tests"]) != 9:
        raise ValueError("Incomplete macro study")
    for m in report["events"]["tests"]:
        sample = tables["macroScores"]
        sample = sample[(sample.family == m["family"]) & (sample.market == m["market"]) &
                        (sample.date >= m["start"]) & (sample.date <= m["end"])]
        if len(sample) != m["n"] or not (sample.date < sample.maturity).all():
            raise ValueError("Inconsistent macro scores")
        for name in ("base", "added"):
            residual = (sample[name]-sample.observed).to_numpy()
            np.testing.assert_allclose(residual @ residual / len(residual), m[name], rtol=0, atol=1e-12)


def publish(folder, report, tables):
    """Seal all machine inputs and report hashes before publishing a versioned SQLite file."""
    releases = folder/"releases"
    releases.mkdir(exist_ok=True)
    report["tables"] = {k: dict(rows=len(v), sha256=sha256(v.to_csv(index=False).encode()).hexdigest())
                        for k, v in tables.items()}
    report["version"] = sha256(encode(report)).hexdigest()[:16]
    release = releases/(report["version"]+".sqlite3")
    blobs = {"report": encode(report), **{k: tables[k].to_csv(index=False).encode()
                                         for k in ("ledger", "cases", "weights", "politics", "macroScores")}}
    with TemporaryDirectory(dir=folder) as work:
        path = Path(work)/"review.sqlite3"
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE artifacts(name TEXT PRIMARY KEY, content BLOB NOT NULL, sha256 TEXT NOT NULL)")
            for k, v in blobs.items():
                db.execute("INSERT INTO artifacts VALUES(?,?,?)", (k, v, sha256(v).hexdigest()))
            for name, frame in tables.items():
                frame.to_sql(name, db, index=False)
            db.execute("CREATE UNIQUE INDEX stock_dates ON ledger(model,date)")
            db.execute("CREATE UNIQUE INDEX month_names ON weights(date,symbol)")
            db.execute("CREATE UNIQUE INDEX ship_dates ON ships(portid,date)")
            db.commit()
            if db.execute("pragma integrity_check").fetchone()[0] != "ok":
                raise ValueError("Failed local integrity check")
        if release.exists():
            with closing(sqlite3.connect(release.as_uri()+"?mode=ro", uri=True)) as db:
                if dict(db.execute("SELECT name,content FROM artifacts")) != blobs:
                    raise ValueError("Non-reproducible release")
        else:
            archive = Path(work)/release.name
            shutil.copyfile(path, archive)
            archive.replace(release)
        path.replace(folder/"review.sqlite3")


def build(root=macro.ROOT):
    root = Path(root).expanduser().resolve()
    sources = sig.register(root)
    folder = root/"round5"
    prices, spread = sig.market(folder/"raw"), sig.credit(folder/"raw")
    x, y, folds = sig.train(prices, spread)
    print("Risk classifiers trained", flush=True)
    stages, ledger, allocations, info = budget.equities(root, prices, x, y)
    proxy, early = budget.proxy(prices, x)
    print("Equity books and early SPY path reconciled", flush=True)
    event_data, factors, ships, scores = events.analyze(root)
    checks = gates(stages, proxy)
    report = dict(stages=stages, models=budget.NAMES, proxy=proxy, folds=folds, inputs=info, events=event_data,
                  sources=sources, links=sig.LINKS, parameters=sig.PARAMS, gates=checks,
                  passed=all(c["passed"] for c in checks))
    cases = pd.json_normalize(event_data["cases"], sep="_")
    cases = cases.drop(columns=[k for k in ("vx", "sp", "oil", "context") if k in cases])
    tables = dict(ledger=ledger, weights=allocations, early=early, forecasts=x.join(y).rename_axis("date").reset_index(),
                  etfs=prices.rename_axis("date").reset_index(), rates=spread.rename_axis("date").reset_index(),
                  macroFactors=factors.rename_axis("date").reset_index(), ships=ships, macroScores=scores,
                  cases=cases, politics=pd.DataFrame(event_data["politics"]["rows"]))
    verify(report, tables)
    if sig.register(root) != sources:
        raise ValueError("Data vintage changed during training")
    publish(folder, report, tables)
    return {k: report[k] for k in ["version", "gates", "passed"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=macro.ROOT)
    parser.add_argument("--register", action="store_true")
    args = parser.parse_args()
    root = args.root.expanduser().resolve()
    print(json.dumps(sig.register(root, create=True) if args.register else build(root), ensure_ascii=False, indent=2))
