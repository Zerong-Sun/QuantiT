"""One post-selection re-entry diagnostic. Never replaces the main study or winner."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd

from . import equity_risk as study, exposure_replay as sim, exposure_review as review
from .exposure_proxy import recovery_target

PLAN = study.PLAN.with_name("EQUITY_RECOVERY_PLAN.md")
BASE = "2fb8d83c2d0d2faa"


def read_snapshot(path):
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as db:
        artifacts = {}
        for name, data, checksum in db.execute("SELECT name,content,sha256 FROM artifacts"):
            if sha256(data).hexdigest() != checksum:
                raise ValueError("Invalid main study snapshot")
            artifacts[name] = data
    report = json.loads(artifacts["report"])
    if report["version"] != BASE or report["winner"] != "vol":
        raise ValueError("Unexpected original selection")
    signals = pd.read_csv(BytesIO(artifacts["signals"]), index_col=0, parse_dates=True,
                          float_precision="round_trip")
    return report, signals


def build(root):
    root = root.expanduser().resolve()
    sources = study.register(root)
    folder = root/"round4"
    plan = folder/"recovery-plan.json"
    if not plan.exists():
        with plan.open("x") as stream:
            json.dump(dict(date=datetime.now().astimezone().isoformat(), sha256=study.digest(PLAN), version=BASE), stream)
    registered = json.loads(plan.read_bytes())
    if registered["sha256"] != study.digest(PLAN) or registered["version"] != BASE:
        raise ValueError("Diagnostic plan changed")
    main, signals = read_snapshot(folder/"review.sqlite3")
    if sources != main["sources"]:
        raise ValueError("Server release differs from research registration")
    market, _ = study.exposure_signals._load_market(root)
    spy = market.SPY
    np.testing.assert_allclose(spy.loc[signals.index], signals.spy, rtol=0, atol=1e-10)
    original = (.14 / study.exposure_signals._volatility(spy.pct_change(fill_method=None), 20)).clip(.1, 1.).dropna()
    np.testing.assert_allclose(original.loc[signals.index], signals.vol, rtol=0, atol=1e-10)
    signals["recovery"] = recovery_target(spy.loc[original.index], original).loc[signals.index]
    weights, opens, closes, info = study.exposure_data.load_inputs(root)
    daily = pd.read_csv(root/"round3/equity/daily-risk.csv", parse_dates=["date"]).set_index("date")
    stages, comparison, ledgers = {}, {}, []
    for stage, (months, _) in study.STAGES.items():
        base = daily.loc[daily.stage == stage, "peers"]
        t = sim.tape(weights[weights.stage == stage], opens, closes, info, signals, base)
        commands = sim.targets(t, base)
        raw = t.values.recovery.to_numpy()
        x, late = raw[1:].copy(), raw[:-1].copy()
        x[-1] = late[-1] = 0
        path = sim.replay(t, x)
        delayed = sim.replay(t, late)
        stress = sim.replay(t, x, fee=2*sim.FEE)
        matched = sim.replay(t, np.r_[np.full(len(x)-1, path.exposure.iloc[:-1].mean()), 0.])
        full, original = sim.replay(t, commands.full), sim.replay(t, commands.vol)
        for key, frame in [("full", full), ("vol", original)]:
            expected = main["stages"][stage]["daily"][key]
            np.testing.assert_allclose(frame.nav, [item["nav"] for item in expected], atol=1e-10, rtol=0)
        for frame, fee in [(path, sim.FEE), (delayed, sim.FEE), (matched, sim.FEE), (stress, 2*sim.FEE)]:
            sim.audit(t, frame, fee)
        m = review.summarize(path, full, stress, delayed, matched, months)
        model = main["stages"][stage]
        model["metrics"]["recovery"] = m
        comparison[stage] = model
        events = [review.episode({"full": full, "vol": original, "recovery": path}, event["year"])
                  for event in model["events"]]
        stages[stage] = dict(original=model["metrics"]["vol"], recovery=m, events=events)
        ledgers.append(path.assign(model="recovery", stage=stage, date=t.dates.strftime("%Y-%m-%d"),
            signal=t.signals[1:].strftime("%Y-%m-%d"), stressNav=stress.nav, delayNav=delayed.nav,
            matchedNav=matched.nav, originalNav=original.nav))
    result = dict(baseVersion=BASE, plan=registered["sha256"], stages=stages,
        rule="SPY 连续两天收在各自的 10 日均线上方，仓位目标至少 75%。连续两天收在均线下方后取消下限。",
        gates=review.checks(comparison, "recovery"))
    result["passed"] = all(item["pass"] for item in result["gates"])
    ledger = pd.concat(ledgers, ignore_index=True)
    result["version"] = sha256(study.encode(result)+ledger.to_csv(index=False).encode()).hexdigest()[:16]
    target = folder/"recovery"
    target.mkdir(exist_ok=True)
    study.publish(target, result, ledger, signals)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=study.ROOT)
    r = build(parser.parse_args().root)
    print(json.dumps({k: r[k] for k in ("version", "passed", "gates")}, ensure_ascii=False, indent=2))
