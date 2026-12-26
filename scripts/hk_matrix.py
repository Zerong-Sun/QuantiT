"""Rebuild a standalone HK research release. Never replaces a previous database."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd
import sklearn

from quantit.research.hk_matrix import data, diagnostics, engine, evaluation, hkex, models, warrants

PLAN = Path(__file__).resolve().parents[1] / "research/hk-matrix/PLAN.md"
PLAN_SHA = "3848eed5aa963f67760b6c564f31c06873a0a9141c945cd36e5c847c7be83e5d"
LOCK_SHA = "2227092a17a6b1c8d4fa4e2c9861fc4e052a1a2ee48c7712a5938bf4da0e79d1"
RELEASE = "HK-Matrix-1"
DATABASE = "20261226.sqlite3"


def datasets(fc):
    p = fc.p
    i, j = np.nonzero(p.eligible.values)
    key = dict(day=p.op.index[i].strftime("%Y-%m-%d"), symbol=p.op.columns[j])
    factors = pd.DataFrame({**key, **{name: a[i, j] for name, a in p.factors.items()}})
    forecasts = pd.DataFrame({**key, **{f"{name}_{h}": a[i, j] for h, table in fc.learned.items()
                                         for name, a in table.items()}})
    env = p.env.copy()
    env["day"] = env.index.strftime("%Y-%m-%d")
    env["eligible"] = p.eligible.sum(axis=1)
    return dict(factors=factors, coverage=p.coverage, context=env, predictions=forecasts,
                fits=pd.DataFrame(fc.fits), coefficients=pd.DataFrame(fc.coef))


def equity(root, work):
    if data.digest(PLAN) != PLAN_SHA:
        raise ValueError("PLAN.md digest changed")
    fc = models.Forecasts(data.panel(root))
    fc.fit(2024)
    initial, dev, _ = engine.simulate(fc, "train")
    validation, val, _ = engine.simulate(fc, "validation")
    lock = engine.choose(validation)
    reference = PLAN.parent / "results/locked.csv"
    if data.digest(reference) != LOCK_SHA:
        raise ValueError("locked.csv digest changed")
    pd.testing.assert_frame_equal(lock, pd.read_csv(reference), rtol=1e-7, atol=1e-9)
    file = work / "locked.csv"
    lock.to_csv(file, index=False)
    lock_sha = data.digest(file)
    print(lock[["model", "selection", "valid"]].to_string(index=False), lock_sha, flush=True)
    diagnostic = evaluation.search_diagnostic(val[0])
    for year in (2025, 2026):
        fc.fit(year)
    review, paths, trades = engine.simulate(fc, "review", set(lock.model))
    matrix = pd.concat([initial, validation, review], ignore_index=True)
    decisions, leverage = evaluation.assess(lock, matrix, paths)
    nav = evaluation.navs(dict(train=dev, validation=val, review=paths), lock)
    if data.digest(file) != lock_sha or not engine.choose(validation).equals(lock):
        raise ValueError("selection drift")
    print(decisions.to_string(index=False), flush=True)
    tables = dict(matrix=matrix, locked=lock, decisions=decisions, nav=nav, trades=trades,
                  leverage=leverage, search=diagnostic, signals=evaluation.signals(fc, lock), **datasets(fc))
    tables["rank_ic"] = diagnostics.cross_section(fc)
    tables["paired_effects"] = diagnostics.paired_effects(matrix)
    return tables, fc.p, lock_sha


def inputs(root):
    wide = root / "research/factor_lab/validation/hk_expanded"
    files = [wide / "members.csv", *wide.glob("hk_*.parquet"),
             *(root / data.FOLDER / "rates").glob("*.json"),
             *(root / "observatory/series" / f"cn_{k}.json" for k in ("pmi", "m2")),
             *(root / "indices_cache" / f"{k}_1d.parquet" for k in ("_HSI", "000300.SS")),
             root / "strategy-lab/macro.sqlite3"]
    for folder in ("reports", "reports_v2", "fundamentals", "pb"):
        files.extend((wide / folder).glob("*.json"))
    return pd.DataFrame([dict(file=f.relative_to(root).as_posix(), sha256=data.digest(f))
                         for f in sorted(files)])


def store(target, tables):
    with closing(sqlite3.connect(target)) as db:
        for key, rows in tables.items():
            if rows.empty:
                raise ValueError(f"empty result: {key}")
            rows.to_sql(key, db, index=False, chunksize=2000)
        for name, fields in [("matrix", "model, split, cost"), ("locked", "model"), ("decisions", "model"),
                             ("nav", "model, split, cost, day"), ("signals", "model, day, symbol"),
                             ("pricing_candidates", "day, symbol, side, contract"),
                             ("pricing_events", "model, day, symbol, side"),
                             ("factors", "day, symbol"), ("predictions", "day, symbol"),
                             ("hkex_events", "model, day, symbol, side, h"),
                             ("wheel_events", "model, day, symbol, side, hold, cost")]:
            db.execute(f"CREATE UNIQUE INDEX idx_{name} ON {name}({fields})")
        db.commit()
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("database integrity")
        for name, rows in tables.items():
            if db.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0] != len(rows):
                raise ValueError(f"row count for {name}")


def publish(root, target):
    target.parent.mkdir(exist_ok=True, parents=True)
    if target.exists():
        raise FileExistsError("Use --output with a new path for a separate replication")
    with TemporaryDirectory(dir=target.parent) as temp:
        work = Path(temp)
        source = inputs(root)
        tables, p, lock_sha = equity(root, work)
        for module in (warrants, hkex):
            tables.update(module.run(root, tables["signals"], p.op, p.close))
            print(module.__name__, "done", flush=True)
        tables["concentration"] = diagnostics.concentration(tables["hkex_events"])
        if not inputs(root).equals(source):
            raise ValueError("input files changed during run")
        tables["sources"] = source
        code = sorted(Path(data.__file__).parent.glob("*.py")) + [Path(__file__), Path(__file__).with_name("next_hk_quality.py")]
        tables["code"] = pd.DataFrame([dict(file=f.name, sha256=data.digest(f)) for f in code])
        tables["release"] = pd.DataFrame([dict(version=RELEASE, cutoff=data.END, currency="HKD",
            created=datetime.now(timezone.utc).isoformat(), plan=PLAN_SHA, lock_sha=lock_sha,
            sklearn=sklearn.__version__, pandas=pd.__version__, numpy=np.__version__)])
        draft = work / "study.sqlite3"
        store(draft, tables)
        os.link(draft, target)
        print("published", target, {k: len(v) for k, v in tables.items()}, flush=True)


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--root", type=Path, default=Path.home()/".quantit")
    args.add_argument("--output", type=Path)
    args.add_argument("--fetch", action="store_true", help="download missing rates and HKEX monthly archives")
    opt = args.parse_args()
    root = opt.root.expanduser().resolve()
    if opt.fetch:
        data.fetch(root)
        hkex.fetch(root)
    publish(root, opt.output or root / data.FOLDER / DATABASE)


if __name__ == "__main__":
    main()
