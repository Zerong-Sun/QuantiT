"""Train and audit the frozen US stock sizing study, then publish a read-only snapshot."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from . import exposure_data, exposure_replay as sim, exposure_review as review, exposure_signals
from .macro import ROOT

PLAN = Path(__file__).resolve().parents[3] / "research/EQUITY_RISK_PLAN.md"
SOURCES = ["equity.sqlite3", "round3/equity/study.json", "round3/equity/daily-risk.csv",
           "round3/equity/ledger.csv", "round3/equity/weights.csv.gz",
           "round3/futures/raw/VIX.csv", "round3/futures/raw/VIX3M.csv", "round4/signals/SPY.json"]
STAGES = {"validation": (47, 987), "test": (35, 732)}


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def register(root, create=False):
    path = root / "round4/registration.json"
    hashes = {key: digest(root/key) for key in SOURCES}
    hashes[PLAN.name] = digest(PLAN)
    if create and not path.exists():
        with path.open("x") as stream:
            json.dump(dict(date=datetime.now().astimezone().isoformat(), sources=hashes), stream, indent=2)
    if not path.exists() or json.loads(path.read_bytes())["sources"] != hashes:
        raise ValueError("Missing registration or changed inputs. Preserve the registered research vintage.")
    return hashes


def lock_selection(folder, selection):
    """Reject a different first choice or validation path, including on reruns."""
    file = folder / "selection.json"
    if not file.exists():
        with file.open("xb") as stream:
            stream.write(encode(selection))
    if file.read_bytes() != encode(selection):
        raise ValueError("Validation decision changed since first selection")


def run_stage(t, reference, bench, stage):
    months, observations = STAGES[stage]
    if (len(t.baskets) != months or len(t.dates) != observations or len(bench) != months
            or not pd.DatetimeIndex(bench.entry).equals(t.dates[list(t.baskets)])):
        raise ValueError("Incomplete benchmark or stock months")
    orders, late = sim.targets(t, reference), sim.targets(t, reference, delay=1)
    paths, metrics, daily, ledgers = {}, {}, {}, []
    fields = ["vol20", "vix", "forecast", "spy", "trend"]
    risk = t.values[fields].iloc[1:].copy()
    risk["signal"] = risk.index.strftime("%Y-%m-%d")
    risk.index = t.dates
    for key in sim.MODELS:
        path = paths[key] = sim.replay(t, orders[key])
        stress = sim.replay(t, orders[key], fee=2*sim.FEE)
        delayed = sim.replay(t, late[key])
        static = np.full(len(path), path.exposure.iloc[:-1].mean())
        static[-1] = 0
        matched = sim.replay(t, static)
        for rows, fee in [(path, sim.FEE), (stress, sim.FEE*2), (delayed, sim.FEE), (matched, sim.FEE)]:
            sim.audit(t, rows, fee)
        metrics[key] = review.summarize(path, paths["full"], stress, delayed, matched, months)
        ledger = path.join(risk).assign(stage=stage, model=key, date=t.dates.strftime("%Y-%m-%d"),
            stressNav=stress.nav, delayNav=delayed.nav, delayTarget=late[key], matchedNav=matched.nav)
        ledgers.append(ledger)
        cols = ["date", "signal", "nav", "drawdown", "exposure", "target", "vol20", "vix", "forecast"]
        daily[key] = ledger[cols].round(10).to_dict(orient="records")
    # A small difference is expected from exact cost funding and no fee on cash acquisitions.
    deviation = float((paths["full"].nav/reference-1).abs().max())
    if deviation > .0002:
        raise ValueError("Full exposure differs from third-round daily marks by >2bp")
    events = [review.episode(paths, y) for y in ((2020, 2022) if stage == "validation" else (2025,))]
    result = dict(start=review.date(t.dates[0]), end=review.date(t.dates[-1]), months=months,
                  equalAnnual=review.annual((1+bench.base).prod(), months),
                  equalStressAnnual=review.annual((1+bench.stressBase).prod(), months),
                  fullRelativeError=deviation, metrics=metrics, daily=daily, events=events)
    return result, pd.concat(ledgers, ignore_index=True)


def publish(folder, report, ledger, signals):
    """Keep earlier versions. Do not replace the current view unless all checks succeed."""
    releases = folder / "releases"
    releases.mkdir(exist_ok=True)
    cols = ["stage", "model", "date", "signal"]
    body = ledger[cols + [c for c in ledger if c not in cols]].to_csv(index=False).encode()
    artifacts = {"report": encode(report), "ledger": body, "signals": signals.to_csv().encode()}
    release = releases / (report["version"]+".sqlite3")
    with TemporaryDirectory(dir=folder) as tmp:
        path = Path(tmp)/"review.sqlite3"
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE artifacts(name TEXT PRIMARY KEY, content BLOB, sha256 TEXT NOT NULL)")
            for name, blob in artifacts.items():
                db.execute("INSERT INTO artifacts VALUES(?,?,?)", (name, blob, sha256(blob).hexdigest()))
            ledger.to_sql("ledger", db, index=False)
            db.execute("CREATE UNIQUE INDEX daily_model ON ledger(stage, model, date)")
            db.commit()
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Release verification failed")
        if release.exists():
            with closing(sqlite3.connect(release.as_uri()+"?mode=ro", uri=True)) as db:
                if dict(db.execute("SELECT name,content FROM artifacts")) != artifacts:
                    raise ValueError("Release collision or non-reproducible artifact")
        else:
            copy = Path(tmp) / release.name
            shutil.copyfile(path, copy)
            copy.replace(release)
        path.replace(folder/"review.sqlite3")


def build(root):
    root = Path(root).expanduser().resolve()
    folder = root/"round4"
    sources = register(root)
    weights, opens, closes, info = exposure_data.load_inputs(root)
    signals, model_info = exposure_signals.build_signals(root)
    for f in model_info["folds"]:
        if not f["train_end"] < f["label_end"] < str(f["year"])+"-01-01" <= f["predict_start"]:
            raise ValueError("Non-causal model fit")
    for item in model_info["sources"]:
        key = "round4/signals/SPY.json" if item["symbol"] == "SPY" else "round3/futures/raw/"+item["symbol"]+".csv"
        if item["sha256"] != sources[key]:
            raise ValueError("Risk inputs have changed")
    ref = pd.read_csv(root/"round3/equity/daily-risk.csv", parse_dates=["date"]).set_index("date")
    bench = pd.read_csv(root/"round3/equity/ledger.csv", parse_dates=["entry"])
    stages, ledgers = {}, []
    for stage in STAGES:
        base = ref.loc[ref.stage == stage, "peers"]
        t = sim.tape(weights[weights.stage == stage], opens, closes, info, signals, base)
        result, rows = run_stage(t, base, bench[(bench.stage == stage) & (bench.model == "peers")], stage)
        if stage == "validation":
            selection = review.select(result["metrics"])
            selection["plan"] = sources[PLAN.name]
            selection["ledger"] = sha256(rows.to_csv(index=False).encode()).hexdigest()
            lock_selection(folder, selection)
            print("Locked validation", selection, flush=True)
        stages[stage] = result
        ledgers.append(rows)
    winner = selection["winner"]
    checks = review.checks(stages, winner)
    ledger = pd.concat(ledgers, ignore_index=True)
    if len(ledger) != sum(n for months, n in STAGES.values())*len(sim.MODELS) or ledger.isna().any().any():
        raise ValueError("Incomplete research ledger")
    if register(root) != sources:
        raise ValueError("Research inputs changed during run")
    report = dict(winner=winner, selection=selection, gates=checks, passed=all(c["pass"] for c in checks),
        models={k: dict(name=name, rule=rule, candidate=k in sim.CANDIDATES) for k, (name, rule) in sim.MODELS.items()},
        stages=stages, training=model_info, data=info, sources=sources,
        notes=[
            "沿用第三轮同行去偏的每月选股。四个候选先按验证日线回撤上限 25% 筛选，再按净年化减半数回撤幅度选出一个。复核不换方案。",
            "收盘生成仓位，下一交易日开盘执行。月内与上次执行目标相差至少 10 个百分点才调仓。VIX 与 VIX3M 另滞后一个交易日。",
            "现金不计息，单边按实际成交额计 10 个基点。收购转现金，零成交额日暂停调仓。满仓与上轮费用近似口径有微小差异。",
            "每日按收盘估值，末日开盘清仓。日线回撤不含盘中最低点，也无法预先避开隔夜跳空。相似仓位对照使用事后平均仓位。",
            "历史成分覆盖约 81.33%，可能存在幸存偏差。复核区间在前轮已看过。仅供研究，未改动模拟或实盘账户。",
        ])
    report["version"] = sha256(encode(report)+ledger.to_csv(index=False).encode()+signals.to_csv().encode()).hexdigest()[:16]
    publish(folder, report, ledger, signals)
    return {key: report[key] for key in ("version", "winner", "passed", "gates")}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--register", action="store_true", help="Seal the plan and raw files without running the replay")
    args = p.parse_args()
    if args.register:
        exposure_signals._load_market(args.root.expanduser())
        print(register(args.root.expanduser(), create=True))
    else:
        print(json.dumps(build(args.root), ensure_ascii=False, indent=2))
