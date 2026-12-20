"""Validate and publish both third-round studies together. Never writes to a trading DB."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from . import core, macro
from .round3_audit import DATES, RETURNS, STAGES, FuturesAudit, StockAudit

BENCHMARK = {"equity": "同池等权", "futures": "持续空一张 VX"}
FREQ = {"equity": 12, "futures": 252}
PLAN = Path(__file__).resolve().parents[3] / "research"
SHARED = ["equity.sqlite3", "futures.sqlite3", "macro.sqlite3"]
CANDIDATES = {"equity": ("path", "peers", "guard"), "futures": ("option", "guard", "rapid")}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def register(root):
    """Record the research data vintage and hypotheses before launching either fit."""
    folder = root / "round3"
    folder.mkdir(exist_ok=True)
    for name, files in [
        ("registration", [root / f for f in SHARED] + [PLAN / "ROUND3_PLAN.md"]),
        ("plans", [PLAN / "EQUITY_V3_PLAN.md", PLAN / "VX_V3_PLAN.md"]),
    ]:
        path = folder / (name + ".json")
        hashes = {f.name: digest(f) for f in files}
        if not path.exists():
            with path.open("x", encoding="utf-8") as fp:
                json.dump(dict(date=datetime.now(timezone.utc).isoformat(), sources=hashes), fp, indent=2)
        stored = json.loads(path.read_bytes())["sources"]
        if any(stored.get(k) != v for k, v in hashes.items()):
            raise ValueError(f"Registered {name} changed. Use a separate research directory.")


def checks(validation, test):
    """Predeclared research gates. Only the validation winner is eligible."""
    return [dict(label=label, passed=bool(passed)) for label, passed in (
        ("验证净年化为正且跑赢基准", validation["annual"] > max(0, validation["base"])),
        ("复核净年化为正且跑赢基准", test["annual"] > max(0, test["base"])),
        ("验证与复核最大回撤均不超过 25%", min(validation["drawdown"], test["drawdown"]) >= -.25),
        ("双方成本翻倍后复核仍盈利且跑赢基准", test["stress"] > max(0, test["stressBase"])),
        ("去掉最佳三个主动区间后仍跑赢基准", test["trimmed"] > 0),
        ("复核至少两年跑赢基准", sum(y["net"] > y["base"] for y in test["years"]) >= 2),
        ("复核主动收益年化均值的 95% 区间下界为正", test["low"] > 0),
    )]


def describe(path, freq):
    result = core.describe(path, freq)
    result["series"] = [dict(date=result["start"], nav=1., base=1., stress=1., stressBase=1.)]
    nav = (path[RETURNS] + 1).cumprod().rename(columns={"net": "nav"})
    nav["date"] = path.exit.dt.strftime("%Y-%m-%d")
    result["series"].extend(nav.to_dict("records"))
    result["years"] = [
        dict(year=int(year), net=float((1 + group.net).prod() - 1), base=float((1 + group.base).prod() - 1))
        for year, group in path.groupby(path.entry.dt.year)
    ]
    return result


def validate_design(doc, ledger, kind):
    models = doc["models"]
    if doc["kind"] != kind or not re.fullmatch("[0-9a-f]{16}", doc["version"]):
        raise ValueError("Wrong study version or market")
    if set(ledger.stage) != set(STAGES) or set(ledger.model) != set(models):
        raise ValueError("Unknown model or stage")
    if ledger.duplicated(["model", "stage", "date"]).any():
        raise ValueError("Duplicate ledger row")
    if not np.isfinite(ledger[RETURNS+["turnover"]]).all().all() or (ledger[RETURNS] <= -1).any().any():
        raise ValueError("Invalid/insolvent portfolio or cost stress")
    roles = [m["role"] for m in models.values()]
    if ({k for k in models if models[k]["role"] == "candidate"} != set(CANDIDATES[kind])
            or roles.count("control") != 1
            or roles.count("ablation") != 1 or set(roles) != {"candidate", "control", "ablation"}):
        raise ValueError("Invalid candidates or controls")
    if (len({f["key"] for f in doc["factors"]}) != 6 or len(doc["factors"]) != 6
            or any(not -1 <= f[s] <= 1 for f in doc["factors"] for s in STAGES)):
        raise ValueError("Invalid factor IC")
    if kind == "futures":
        lag = ledger.date - pd.to_datetime(ledger.observed)
        if not lag.dt.days.between(1, 7).all():
            raise ValueError("Premature or stale options inputs")
    folds = doc["folds"]
    cutoffs = ledger.groupby(ledger.entry.dt.year).date.min()
    if [f["year"] for f in folds] != list(range(2020, 2027)):
        raise ValueError("Missing annual fold")
    last_count = 0
    for fold in folds:
        cutoff = pd.Timestamp(fold["cutoff"])
        if not (pd.Timestamp(fold["last"]) < cutoff == cutoffs.loc[fold["year"]] and fold["n"] > last_count):
            raise ValueError("Training date crosses first signal or training sample did not expand")
        last_count = fold["n"]


def evaluate(doc, ledger, kind, audit):
    validate_design(doc, ledger, kind)
    models, validation = [], {}
    for key, meta in doc["models"].items():
        record = dict(key=key, role=meta["role"], title=meta["title"], description=meta["description"],
                      checks=[], passed=False)
        for stage in STAGES:
            path = ledger[ledger.stage.eq(stage) & ledger.model.eq(key)].sort_values("date").reset_index(drop=True)
            audit.verify(path, stage, key, record["role"])
            if stage == "validation" and record["role"] == "candidate":
                validation[key] = path
            record[stage] = describe(path, FREQ[kind])
        models.append(record)
    # The serialized JSON may be sorted alphabetically. Use the registered tie order.
    winner = core.select({k: validation[k] for k in CANDIDATES[kind]}, FREQ[kind])
    if winner != doc["winner"]:
        raise ValueError("Winner differs from validation-only ranking")
    chosen = next(m for m in models if m["key"] == winner)
    chosen["checks"] = checks(chosen["validation"], chosen["test"])
    chosen["passed"] = all(c["passed"] for c in chosen["checks"])
    return dict(kind=kind, winner=winner, version=doc["version"], models=models,
                benchmark=BENCHMARK[kind], factors=doc["factors"], folds=doc["folds"], note=doc["note"])


def inputs(root):
    folder = root / "round3"
    files = [folder / name for name in ("registration.json", "plans.json")]
    for kind in BENCHMARK:
        files.extend(folder / kind / name for name in ("study.json", "ledger.csv"))
        version = json.loads((folder / kind / "study.json").read_bytes())["version"]
        if not re.fullmatch("[0-9a-f]{16}", version):
            raise ValueError("Invalid study version")
        prefix = "decision" if kind == "futures" else "validation"
        files.append(folder / kind / f"{prefix}-{version}.json")
    weights = folder / "equity" / "weights.csv.gz"
    files.append(weights if weights.exists() else weights.with_suffix(""))
    files.extend(sorted((folder / "equity").glob("daily-risk.*")))
    return {str(f.relative_to(folder)): digest(f) for f in files}


def add_daily(folder, study):
    """Show intra-month risk without changing the predeclared monthly gate."""
    from .daily_risk import risk

    path = folder / "daily-risk.json"
    if not path.exists():
        return
    stats = json.loads(path.read_bytes())
    if stats["version"] != study["version"]:
        raise ValueError("Daily risk study belongs to another fit")
    frame = pd.read_csv(folder / "daily-risk.csv", parse_dates=["date"], float_precision="round_trip")
    for stage in STAGES:
        marks = frame[frame.stage == stage].set_index("date").drop(columns="stage")
        if (marks.empty or not marks.index.is_monotonic_increasing or marks.index.has_duplicates
                or not np.isfinite(marks.values).all() or (marks.values <= 0).any()):
            raise ValueError("Invalid daily marks")
        for model in study["models"]:
            key = model["key"]
            result = model[stage]
            series = marks[[key, "equal"]].rename(columns={key: "nav", "equal": "base"})
            daily = risk(series.nav)
            if (daily != stats[stage][key] or risk(series.base) != stats[stage]["equal"]
                    or str(marks.index[0].date()) != result["start"]
                    or str(marks.index[-1].date()) != result["end"]
                    or not np.allclose(series.iloc[-1], [result["series"][-1][k] for k in ("nav","base")],
                                       rtol=0., atol=1e-10)):
                raise ValueError("Daily and monthly NAV disagree")
            series["date"] = marks.index.strftime("%Y-%m-%d")
            result["daily"] = dict(**daily, baseDrawdown=stats[stage]["equal"]["drawdown"],
                                   series=series.to_dict("records"))


def verify_binding(root, doc, study):
    """Reconcile the preregistered inputs and validation-only checkpoint with both ledgers."""
    kind = study["kind"]
    folder = root / "round3" / kind
    files = {f: root / f for f in (kind + ".sqlite3", "macro.sqlite3")}
    if kind == "equity":
        sources = doc["sources"]
        files["EQUITY_V3_PLAN.md"] = PLAN / "EQUITY_V3_PLAN.md"
        files["equity_v3.py"] = Path(__file__).with_name("equity_v3.py")
        prefix = "validation"
    else:
        sources = {**doc["source"], **doc["code"], "VX_V3_PLAN.md": doc["planHash"],
                   "ledger.csv": doc["ledgerSha256"]}
        files["VX_V3_PLAN.md"] = PLAN / "VX_V3_PLAN.md"
        files["ledger.csv"] = folder / "ledger.csv"
        for f in ("VIX.csv", "SKEW.csv", "VIX3M.csv", "VVIX.csv"):
            files[f] = folder / "raw" / f
        for f in ("vx.py", "vx_v2.py", "vx_v3.py"):
            files[f] = Path(__file__).with_name(f)
        prefix = "decision"
    if any(digest(path) != sources[name] for name, path in files.items()):
        raise ValueError("Training inputs differ from registered vintage")
    path = folder / f"{prefix}-{study['version']}.json"
    lock = json.loads(path.read_bytes())
    if lock["winner"] != study["winner"] or lock["version"] != study["version"]:
        raise ValueError("Validation winner changed")
    for model in study["models"]:
        if model["role"] == "candidate":
            val = model["validation"]
            score = lock["scores"][model["key"]]
            if kind == "futures":
                score = score["score"]
            if not np.isclose(score, val["annual"] + .5*val["drawdown"], atol=1e-10, rtol=0.):
                raise ValueError("Validation score changed after model choice")


def review(root=macro.ROOT):
    root = Path(root).expanduser().resolve()
    folder = root / "round3"
    if not all((folder / f).is_file() for f in ("registration.json", "plans.json")):
        raise ValueError("Register research inputs before fitting with --register")
    register(root)
    before = inputs(root)
    data, ledgers = {}, {}
    for kind in BENCHMARK:
        src = folder / kind
        doc = json.loads((src / "study.json").read_bytes())
        ledger = pd.read_csv(src / "ledger.csv", parse_dates=DATES, float_precision="round_trip")
        audit = (StockAudit(root, src, set(doc["models"])) if kind == "equity" else FuturesAudit(root))
        data[kind] = evaluate(doc, ledger, kind, audit)
        verify_binding(root, doc, data[kind])
        if kind == "equity":
            add_daily(src, data[kind])
        ledgers[kind] = (src / "ledger.csv").read_bytes()
    register(root)
    if before != inputs(root):
        raise ValueError("Training artifacts changed during review")
    version = hashlib.sha256(encode([before, data])).hexdigest()[:16]
    report = dict(version=version, built=datetime.now(timezone.utc).isoformat(), markets=data, inputs=before)
    payload = encode(report)
    # Readers see either complete release, including the same ledgers used for the UI.
    with TemporaryDirectory(dir=folder) as tmp:
        path = Path(tmp) / "review.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE artifacts(name TEXT PRIMARY KEY, content BLOB, sha256 TEXT)")
            for name, body in {"report": payload, **ledgers}.items():
                db.execute("INSERT INTO artifacts VALUES(?,?,?)", (name, body, hashlib.sha256(body).hexdigest()))
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Corrupt study DB")
        archive = folder / "releases"
        archive.mkdir(exist_ok=True)
        target = archive / (version + ".sqlite3")
        if not target.exists():
            shutil.copyfile(path, target)
        path.replace(folder / path.name)
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, default=macro.ROOT)
    cli.add_argument("--register", action="store_true", help="Freeze plans and sources before fitting")
    args = cli.parse_args()
    if args.register:
        register(args.root.expanduser().resolve())
    else:
        report = review(args.root)
        print(report["version"])
        for kind, study in report["markets"].items():
            chosen = next(m for m in study["models"] if m["key"] == study["winner"])
            print(kind, study["winner"], chosen["passed"], chosen["checks"])
