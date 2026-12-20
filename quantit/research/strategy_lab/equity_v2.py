"""Frozen nonlinear US stock selection on the monthly strategy-lab panel.

Run via python -m quantit.research.strategy_lab.equity_v2. Inference needs only
the local numeric tree tables, not a pickle or a live training environment.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from quantit.research import equity_data
from . import core, equity, macro

CANDIDATES = {
    "trees": "双树集成",
    "blend": "趋势融合",
    "defensive": "风险调整融合",
}
TITLES = {**CANDIDATES, "momentum": "一代跳月动量"}
DESCRIPTIONS = {
    "trees": "极端随机树预测收益排序，梯度提升树预测标准化超额。两组预测分别排名，再按等权合并。",
    "blend": "双树占 30%，其余按长短跳月动量、年内高点位置与六因子残差合成趋势得分。",
    "defensive": "在趋势融合基础上，VIX 高于 25 或政策利率上调时，按下行风险降低高风险股票的排序。",
    "momentum": "一代对照，按跳过最近一个月的 12 个月涨幅排序。",
}
FIELDS = equity_data.FEATURES
INPUTS = FIELDS + list(macro.LABELS)


def prepare(frame, root):
    df = frame.sort_values(["date", "symbol"]).reset_index(drop=True)
    if (df.empty or df[["symbol", "date"]].isna().any().any()
            or df.duplicated(["date", "symbol"]).any()
            or df.groupby("date").size().min() < 200
            or not np.isfinite(df[FIELDS].to_numpy()).all()):
        raise ValueError("Incomplete monthly stock universe")
    context = macro.features(df.date.unique(), root)
    data = df[["date", "symbol"]].join(context, on="date")
    data[FIELDS] = equity.ranks(df, FIELDS)
    return df, data


def _tree(estimator):
    t = estimator.tree_
    return [t.children_left.tolist(), t.children_right.tolist(), t.feature.tolist(),
            t.threshold.tolist(), t.value[:, 0, 0].tolist()]


def _predict(trees, x, rate, intercept=0.):
    # sklearn compares float32 inputs against float64 thresholds.
    y = np.full(len(x), float(intercept))
    for table in trees:
        left, right, j, threshold, leaf = map(np.asarray, table)
        nodes = np.zeros(len(x), dtype=int)
        for _ in range(7):
            active = np.flatnonzero(left[nodes] != -1)
            if not len(active):
                break
            node = nodes[active]
            nodes[active] = np.where(x[active, j[node]] <= threshold[node], left[node], right[node])
        else:
            raise ValueError("Tree depth exceeds frozen architecture")
        y += rate * leaf[nodes]
    return y


def predict(model, data):
    if model["inputs"] != INPUTS:
        raise ValueError("Frozen model schema does not match")
    x = data[INPUTS].to_numpy(dtype=np.float32)
    if not np.isfinite(x).all():
        raise ValueError("Nonfinite model inputs")
    return pd.DataFrame({
        "extra": _predict(model["extra"], x, 1 / len(model["extra"])),
        "boost": _predict(model["boost"], x, model["rate"], model["intercept"]),
    }, index=data.index)


def train(df, data, cutoff):
    from sklearn.ensemble import ExtraTreesRegressor, GradientBoostingRegressor
    from threadpoolctl import threadpool_limits

    rows = df[df.exit.lt(cutoff)]
    by_date = rows.groupby("date").ret
    inputs = data.loc[rows.index]
    x = inputs[INPUTS].to_numpy(dtype=np.float32)
    w = 1 / by_date.transform("size")
    rank = equity.ranks(rows, ["ret"]).ret
    y = ((rows.ret - by_date.transform("mean")) / by_date.transform("std")).clip(-2.5, 2.5)
    if rows.date.nunique() < 36 or not np.isfinite(y).all():
        raise ValueError("Insufficient usable history")
    common = dict(n_estimators=48, min_samples_leaf=200, random_state=42)
    forest = ExtraTreesRegressor(**common, max_depth=6, n_jobs=1, max_features=.7)
    boost = GradientBoostingRegressor(**common, max_depth=3, learning_rate=.05, max_features=.7)
    with threadpool_limits(limits=1):
        forest.fit(x, rank, sample_weight=w)
        boost.fit(x, y, sample_weight=w)
        model = dict(inputs=INPUTS, extra=[_tree(t) for t in forest.estimators_],
                     boost=[_tree(t) for t in boost.estimators_[:, 0]],
                     rate=boost.learning_rate, intercept=float(boost.init_.constant_.item()))
        check = predict(model, inputs)
        np.testing.assert_allclose(check.extra, forest.predict(x), atol=1e-12, rtol=0)
        np.testing.assert_allclose(check.boost, boost.predict(x), atol=1e-12, rtol=0)
    importance = (forest.feature_importances_ + boost.feature_importances_) / 2
    model["fit"] = dict(samples=len(rows), months=rows.date.nunique(),
                        through=str(rows.exit.max().date()), cutoff=str(cutoff.date()),
                        importance=dict(zip(INPUTS, importance.tolist())))
    return model


def scores(model, data):
    predictions = predict(model, data)
    ranked = equity.ranks(data[["date", "symbol"]].join(predictions), ["extra", "boost"])
    trees = ranked.mean(axis=1)
    prior = .5*data.mom12 + .2*data.mom6 + .15*data.high52 + .15*data.residual
    blend = .7*prior + .3*trees
    pressure = data.vix.gt(25) | data.policy.gt(0)
    defensive = blend.where(~pressure, .75*blend - .25*data.downside)
    return dict(trees=trees, blend=blend, defensive=defensive, momentum=data.mom12)


def load_frozen(day, root=macro.ROOT, version=None):
    """Load the tested model and enforce the freeze date and optional version pin."""
    root = Path(root)
    with closing(sqlite3.connect((root.resolve() / "equity-v2.sqlite3").as_uri() + "?mode=ro",
                                 uri=True)) as db:
        stored, winner, body = db.execute(
            "SELECT version,winner,body FROM fits WHERE stage='test'").fetchone()
    if version is not None and version != stored:
        raise ValueError("Requested model version does not match")
    model = json.loads(body)
    if pd.Timestamp(day) < pd.Timestamp(model["fit"]["cutoff"]):
        raise ValueError("Signal date precedes model freeze")
    return model, winner


def target_weights(frame, root=macro.ROOT, version=None):
    """Single complete monthly signal cross-section -> weights indexed by symbol."""
    if frame.date.nunique() != 1:
        raise ValueError("Supply exactly one complete signal date")
    model, winner = load_frozen(frame.date.min(), root, version)
    df, data = prepare(frame, root)
    weight = equity.target_weights(df, scores(model, data)[winner])
    return weight.set_axis(df.symbol).rename("weight")


def period(panel, root, start, stop):
    rows = panel[panel.entry.ge(start) & panel.exit.lt(stop)]
    df, x = prepare(panel.loc[panel.date <= rows.date.max()], root)
    model = train(df, x, rows.date.min())
    use = df.entry.ge(start) & df.exit.lt(stop)
    sample = df[use].assign(policy=x.policy[use])
    equal = 1 / sample.groupby("date").symbol.transform("size")
    benchmark = equity.replay(sample, equal)
    paths, picks = {}, []
    for key, score in scores(model, x[use]).items():
        w = equity.target_weights(sample, score)
        path = equity.replay(sample, w)
        path["base"], path["stressBase"] = benchmark.net, benchmark.stress
        paths[key] = path
        cols = ["date", "symbol", "sector", "ret", "entry", "exit"]
        picks.append(sample[cols].assign(model=key, score=score, weight=w))
    return model, paths, pd.concat(picks, ignore_index=True)


def select(paths):
    return core.select({key: paths[key] for key in CANDIDATES}, 12)


def orders(picks):
    """Signed trade weights on pre-fee NAV. Include dropped names and final liquidation."""
    entries = picks.pivot(index="entry", columns="symbol", values="weight").fillna(0)
    marked = picks.assign(value=picks.weight * (1 + picks.ret)).pivot(
        index="exit", columns="symbol", values="value").fillna(0)
    if not entries.index[1:].equals(marked.index[:-1]):
        raise ValueError("Monthly dates do not line up")
    prev = marked.div(marked.sum(axis=1), axis=0)
    diff = entries.sub(prev, fill_value=0).rename_axis("trade_date")
    changes = diff.stack()
    return changes[changes.ne(0)].rename("signed_weight").reset_index()


def _dump(body):
    return json.dumps(body, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _write(db, datasets, signal, version, report, source):
    from . import audit

    db.execute("CREATE TABLE fits(stage PRIMARY KEY, version, winner, body)")
    ledgers, selections, tapes = [], [], []
    for stage, (model, paths, picks) in datasets.items():
        db.execute("INSERT INTO fits VALUES(?,?,?,?)",
                   (stage, version, report["winner"], _dump(model)))
        selections.append(picks.assign(stage=stage))
        for key, ledger in paths.items():
            ledgers.append(ledger.assign(stage=stage, model=key))
            tape = orders(picks[picks.model == key])
            tapes.append(tape.assign(stage=stage, model=key))
            audit.check(tape.signed_weight.abs().sum(), ledger.turnover.sum())
    pd.concat(ledgers).to_sql("equity_ledger", db, index=False)
    pd.concat(selections).to_sql("equity_inputs", db, index=False)
    pd.concat(tapes).to_sql("trade_weights", db, index=False)
    signal.to_sql("pending", db, index=False)
    db.execute("CREATE UNIQUE INDEX pick ON equity_inputs(stage,model,date,symbol)")
    db.execute("ATTACH DATABASE ? AS source", (source.as_uri() + "?mode=ro",))
    audit.cross_check(db, "equity", report)
    db.commit()
    if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
        raise ValueError("Failed SQLite integrity check")


def _summary(report, panel, test, latest, root):
    data, x = prepare(latest, root)
    model, paths, picks = test
    gaps = root / "equity.differences.csv"
    if gaps.is_file():
        gaps = pd.read_csv(gaps, parse_dates=["entry", "exit"])
    else:
        gaps = None
    pending = []
    for key, score in scores(model, x).items():
        row = report["models"][key]
        row["validation_metrics"] = row.pop("validation")
        row["validation"] = row["validation_metrics"]["annual"]
        row.update({k: row["metrics"][k] for k in ("annual", "drawdown", "base", "stress")})
        row["benchmark"] = "同池等权"
        row["description"] = DESCRIPTIONS[key] + " 取前 20% 等权，每月首开调仓。"
        row["note"] = "已见过复核期的探索性试验。成分覆盖不完整，单边成本 10 基点。"
        row["vs_momentum"] = core.describe(paths[key].assign(
            base=paths["momentum"].net, stressBase=paths["momentum"].stress), 12)
        chosen = picks[picks.model == key].copy()
        active = chosen.weight - 1 / chosen.groupby("date").symbol.transform("size")
        sectors = (active * chosen.ret).groupby(chosen.sector).sum().sort_values(ascending=False)
        row["gross_active_by_sector"] = sectors.to_dict()
        if gaps is not None:
            row["alternative"] = equity.sensitivity(panel, picks.assign(stage="test"), gaps, key)
        weights = equity.target_weights(data, score)
        current = data[["symbol", "sector"]].assign(weight=weights, score=score)
        pending.append(current.assign(model=key, date=data.date, entry=data.entry))
        row["signal"] = dict(date=str(data.date.iloc[0].date()), entry=str(data.entry.iloc[0].date()),
                             count=len(data), holdings=current[weights.gt(0)].sort_values(
                                 "score", ascending=False).to_dict("records"))
    return pd.concat(pending, ignore_index=True)


def build(root=macro.ROOT):
    root = Path(root).resolve()
    source = root / "equity.sqlite3"
    inputs = [source, root / "macro.sqlite3"]
    gaps = root / "equity.differences.csv"
    if gaps.exists():
        inputs.append(gaps)
    hashes = {p.name: sha256(p.read_bytes()).hexdigest() for p in inputs}
    panel = equity_data.load_panel(source)
    latest = equity_data.load_latest(source)
    if ((panel.date >= panel.entry).any() or (panel.entry >= panel.exit).any()
            or latest.date.nunique() != 1 or latest.date.min() <= panel.date.max()
            or latest.ret.notna().any() or not np.isfinite(panel.ret).all()):
        raise ValueError("Market snapshot dates and labels invalid")
    val = period(panel, root, "2020-01-01", "2024-01-01")
    winner = select(val[1])
    test = period(panel, root, "2024-01-01", "2100-01-01")
    report = core.result(winner, TITLES, val[1], test[1], 12)
    report.update(kind="equity", hashes=hashes, train=test[0]["fit"], initial=val[0]["fit"])
    version = sha256(_dump([hashes, test[0], winner, DESCRIPTIONS]).encode()).hexdigest()[:16]
    report.update(version=version, built=datetime.now(timezone.utc).isoformat())
    with TemporaryDirectory(dir=root) as temp:
        tmp = Path(temp) / "equity-v2.sqlite3"
        target = Path(temp) / "equity-v2.json"
        audit_report = json.loads(_dump(report))
        signal = _summary(report, panel, test, latest, root)
        with closing(sqlite3.connect(tmp, uri=True)) as db:
            _write(db, {"validation": val, "test": test}, signal, version, audit_report, source)
        target.write_text(_dump(report))
        if hashes != {p.name: sha256(p.read_bytes()).hexdigest() for p in inputs}:
            raise ValueError("Sources changed while fitting")
        tmp.replace(root / tmp.name)
        target.replace(root / target.name)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=macro.ROOT)
    result = build(parser.parse_args().root)
    print(result["winner"], result["version"])
    for name, row in result["models"].items():
        print(name, row["metrics"], row.get("alternative"))
