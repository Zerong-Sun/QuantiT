"""Train locally and atomically publish a checked read-only workbench snapshot."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import shutil
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from quantit.research import futures_data
from quantit.research.strategy_lab.audit import cross_check
from quantit.research.strategy_lab import equity, macro, vx


def encode(obj):
    if isinstance(obj, pd.Timestamp):
        return str(obj.date())
    if isinstance(obj, np.generic):
        return obj.item()
    raise TypeError(str(type(obj)))


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, default=encode, separators=(",", ":"))


def run_study(kind, root):
    if kind == "equity":
        from quantit.research import equity_data
        path = root / "equity.sqlite3"
        panel = equity_data.load_panel(path)
        latest = equity_data.load_latest(path)
        bundle = equity.study(panel, latest, list(equity_data.FEATURES), equity_data.LABELS, "mom12", root)
        bundle[0]["source"] = equity_data.summary(path)
        differences = path.with_suffix(".differences.csv")
        if differences.exists():
            gaps = pd.read_csv(differences, parse_dates=["entry", "exit"])
            for model, values in bundle[0]["models"].items():
                values["alternative"] = equity.sensitivity(panel, bundle[-1], gaps, model)
    else:
        path = root / "futures.sqlite3"
        from quantit.research import vx_spread
        bundle = vx.study(futures_data.load_vx(path), root)
        bundle[0]["source"] = futures_data.vx_info(path)
        bundle[0]["spread"] = vx_spread.study(path)
        results, exploration = vx.cooling(futures_data.load_vx(path))
        earlier = root / "vx-early.sqlite3"
        if earlier.exists():
            reverse, older = vx.cooling(futures_data.load_vx(earlier), early=True)
            results = reverse + results
            exploration = pd.concat([older, exploration], ignore_index=True)
        bundle[0]["cooling"] = results
        bundle[3]["exploration"] = exploration
    return bundle


def save(db, kind, bundle):
    out, val, paths, models, records = bundle
    scalers = models.pop("scale", {})
    if "exploration" in models:
        models.pop("exploration").to_sql("cooling_ledger", db, index=False)
    for phase, fits in models.items():
        for key, model in fits.items():
            db.execute("INSERT INTO coefficients VALUES(?,?,?,?)",
                       (kind, phase, key, dump(dict(**model.record(), macro=scalers.get(phase)))))
    results = pd.concat([path.assign(model=k, stage=stage) for stage, source in
                         [("validation", val), ("test", paths)] for k, path in source.items()])
    results.to_sql(kind + "_ledger", db, index=False)
    db.execute(f"CREATE UNIQUE INDEX idx_{kind} ON {kind}_ledger(model,stage,date)")
    records.to_sql(kind + "_inputs", db, index=False)
    return out


def publish(root, kinds):
    root = Path(root).resolve()
    with TemporaryDirectory(dir=root) as wd:
        for kind in kinds:
            target = root / (kind + "-study.sqlite3")
            tmp = Path(wd) / target.name
            inputs = [root / (name + ".sqlite3") for name in (kind, "macro")]
            optional = root / ("vx-early.sqlite3" if kind == "futures" else "equity.differences.csv")
            if optional.exists():
                inputs.append(optional)
            hashes = {p.name: sha256(p.read_bytes()).hexdigest() for p in inputs}
            bundle = run_study(kind, root)
            with closing(sqlite3.connect(tmp, uri=True)) as db:
                db.execute("CREATE TABLE coefficients(market,stage,model,parameters)")
                report = save(db, kind, bundle)
                db.execute("ATTACH DATABASE ? AS source", (inputs[0].as_uri() + "?mode=ro",))
                cross_check(db, kind, report)
                with closing(sqlite3.connect(inputs[1].as_uri() + "?mode=ro", uri=True)) as ctx:
                    report["sources"] = pd.read_sql("SELECT * FROM sources", ctx).to_dict("records")
                    report["events"] = pd.read_sql(
                        "SELECT substr(observed,1,10) AS date, upper, change FROM policy_events ORDER BY observed DESC LIMIT 12",
                        ctx).to_dict("records")
                report["labels"] = macro.LABELS
                report["kind"] = kind
                report["hashes"] = hashes
                report["version"] = sha256(dump(report).encode()).hexdigest()[:16]
                report["built"] = datetime.now(timezone.utc).isoformat()
                db.execute("CREATE TABLE snapshot(body TEXT NOT NULL)")
                db.execute("INSERT INTO snapshot VALUES(?)", (dump(report),))
                db.commit()
                if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise ValueError("Snapshot integrity error")
            if hashes != {p.name: sha256(p.read_bytes()).hexdigest() for p in inputs}:
                raise ValueError("Source snapshot changed during fit")
            archive = root / "archive"
            archive.mkdir(exist_ok=True)
            saved = archive / f"{kind}-{report['version']}.sqlite3"
            if not saved.exists():
                archived = Path(wd) / saved.name
                shutil.copyfile(tmp, archived)
                archived.replace(saved)
            tmp.replace(target)
            print(kind, report["winner"], report["version"], flush=True)
            for key, item in report["models"].items():
                print(key, dump(item["metrics"]), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=macro.ROOT)
    parser.add_argument("--market", choices=("equity", "futures", "both"), default="both")
    parser.add_argument("--prepare", action="store_true", help="Build inputs, using cached files where possible")
    parser.add_argument("--refresh-macro", action="store_true")
    args = parser.parse_args()
    kinds = ("futures", "equity") if args.market == "both" else (args.market,)
    if args.prepare or args.refresh_macro:
        macro.build(args.root, args.refresh_macro)
    if args.prepare:
        if "futures" in kinds:
            futures_data.build_vx(args.root / "futures.sqlite3")
        if "equity" in kinds:
            from quantit.research import equity_data
            equity_data.build(args.root / "equity.sqlite3", fetch=True)
    publish(args.root, kinds)
