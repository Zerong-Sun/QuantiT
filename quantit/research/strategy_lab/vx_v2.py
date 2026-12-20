"""Offline VX forest fitting and deterministic scoring. No order interface."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from quantit.research import futures_data
from . import core, macro, vx

HEADS = ["profit", "adverse"]
MARKET = list(vx.LABELS) + ["ret", "mom3", "volRatio", "rel21", "rel63", "distHigh", "tail"]
EXTERNAL = ["vix", "slope", "shock", "policy"]
TITLES = {
    "forest": "VX 量价森林",
    "risk": "VX 不利波动过滤",
    "context": "VX 宏观风险森林",
    "brake": "VX 上冲过滤对照",
    "penalty": "VX 不利点差对照",
}
PRIMARY = ("forest", "risk", "context")
DESC = {
    "forest": "极端随机树预测次日结算起十期空头点差，五日均值超过开平费才持有。",
    "risk": "在量价预测中扣减预期最大不利点差的 15%，快速上冲时退出。",
    "context": "加入美债利差、政策、短债冲击和 VIX 现货，扣减不利点差并过滤上冲。",
    "brake": "事后归因。只在量价森林上增加快速上冲过滤，未参与选型。",
    "penalty": "事后归因。只扣减预期最大不利点差的 15%，未参与选型。",
}
HORIZON = 10
ROUND_TRIP = 2 * vx.COST / vx.MULTIPLIER
SEED = 20261220
FORWARD_DATE = "2024-01-01"


def features(x: pd.DataFrame, root=macro.ROOT, with_macro=True) -> pd.DataFrame:
    """All predictor columns end at signal close. Forward labels stay separate."""
    if len(x) < 68:
        raise ValueError("At least 68 VX sessions required")
    if not np.isfinite(x[["settle", "second", "third", "volume"]]).all().all() or (
        x[["settle", "second", "third", "volume"]] <= 0
    ).any().any():
        raise ValueError("Missing VX settlement or liquidity")
    f = vx.prepare(x)
    points = x.exit_settle - x.settle.shift(1)
    f["ret"] = x.ret
    f["mom3"] = points.rolling(3).sum()
    f["volRatio"] = x.ret.rolling(5).std() / x.ret.rolling(63).std().clip(lower=1e-6)
    for n in (21, 63):
        f["rel" + str(n)] = x.settle / x.settle.rolling(n).mean() - 1.
    f["distHigh"] = x.settle / x.settle.rolling(21).max() - 1.
    f["tail"] = x.ret.rolling(21).max()
    f = f.loc[x.index[63:]].drop(columns=["target"])
    if not np.isfinite(f[MARKET].values).all():
        raise ValueError("Invalid VX predictors")
    if with_macro:
        f = f.join(macro.features(f.index, root)[EXTERNAL])
    else:
        f["policy"] = np.nan
    # Derived forward labels and execution marks are excluded from the predictor list.
    changes = pd.concat([points.shift(-i) for i in range(2, HORIZON + 2)], axis=1)
    running = changes.cumsum(axis=1, skipna=False)
    f["profit"] = -running.iloc[:, -1]
    f["adverse"] = running.max(axis=1, skipna=False).clip(lower=0.)
    f["mature"] = x.index.to_series().shift(-HORIZON-1)
    return f


def forest_record(train, cols):
    """Store only numeric trees. Forward scoring does not deserialize Python objects."""
    from sklearn.ensemble import ExtraTreesRegressor

    if len(train) < 300 or not np.isfinite(train[cols + HEADS].values).all():
        raise ValueError("Incomplete training data")
    forest = ExtraTreesRegressor(
        n_estimators=192, min_samples_leaf=48, max_depth=6, max_features=.5,
        random_state=SEED, n_jobs=1,
    ).fit(train[cols].to_numpy(), train[HEADS].to_numpy())
    nodes = []
    for estimator in forest.estimators_:
        t = estimator.tree_
        nodes.append({
            "feature": t.feature.tolist(), "threshold": t.threshold.tolist(),
            "left": t.children_left.tolist(), "right": t.children_right.tolist(),
            "value": t.value[:, :, 0].tolist(),
        })
    result = dict(columns=cols, trees=nodes, importance=forest.feature_importances_.tolist())
    np.testing.assert_allclose(
        evaluate(train, result).values, forest.predict(train[cols].to_numpy()), atol=1e-10, rtol=0.
    )
    return result


def evaluate(frame, record):
    data = frame[record["columns"]].to_numpy(dtype=np.float32)
    if not np.isfinite(data).all() or not record["trees"]:
        raise ValueError("Incomplete forest or input")
    result = np.zeros((len(frame), 2))
    for t in record["trees"]:
        nodes = np.zeros(len(frame), dtype=int)
        left, right = np.asarray(t["left"]), np.asarray(t["right"])
        split, threshold = np.asarray(t["feature"]), np.asarray(t["threshold"])
        for _ in range(6):
            rows = np.flatnonzero(left[nodes] >= 0)
            if not len(rows):
                break
            i = nodes[rows]
            nodes[rows] = np.where(data[rows, split[i]] <= threshold[i], left[i], right[i])
        if (left[nodes] >= 0).any():
            raise ValueError("Unresolved forest leaf")
        result += np.asarray(t["value"])[nodes]
    return pd.DataFrame(result/len(record["trees"]), index=frame.index, columns=HEADS)


def signals(f, forecasts, key):
    if key not in TITLES or not forecasts.index.equals(f.index):
        raise ValueError("Unknown VX model or misaligned dates")
    risk = key in {"risk", "context", "penalty"}
    out = forecasts.copy()
    out["score"] = (out.profit - (.15 if risk else 0.) * out.adverse).rolling(5).mean()
    out["blocked"] = (f.mom5 > .2*f.level) & (f.mom3 > 0) & (key in {"risk", "context", "brake"})
    out["position"] = -((out.score > ROUND_TRIP) & ~out.blocked).astype(int)
    return out


def fit(f, start, end):
    train, test = core.split(f, start, end)
    records = {key: forest_record(f[train], cols) for key, cols in [
        ("market", MARKET), ("context", MARKET + EXTERNAL)]}
    return records, dict(samples=int(train.sum()), last=str(f.mature[train].max().date()),
                         firstSignal=str(f.date[test].min().date()))


def replay(f, records, start, end):
    active = f.entry.ge(start) & f.exit.lt(end)
    forecasts = {k: evaluate(f, model) for k, model in records.items()}
    sub = f[active]
    base = vx.replay(sub, pd.Series(-1, index=sub.index))
    paths = {}
    for k in TITLES:
        decisions = signals(f, forecasts["context" if k == "context" else "market"], k)[active]
        if decisions.score.isna().any():
            raise ValueError("Missing VX score")
        path = vx.replay(sub, decisions.position)
        for col in ["profit", "adverse", "score", "blocked"]:
            path["pred_" + col] = decisions[col].values
        path["base"] = base.net
        path["stressBase"] = base.stress
        paths[k] = path
    return paths


def _encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _signal(x, f, key, fitted):
    if key not in TITLES:
        raise ValueError("Unknown VX model")
    frame = f.tail(5)
    pred = evaluate(frame, fitted["context" if key == "context" else "market"])
    latest = signals(frame, pred, key).iloc[-1]
    if not np.isfinite(latest.score):
        raise ValueError("Invalid VX score")
    reason = f"近五日平均预测分数 {latest.score:.3f} 点，开平费用 {ROUND_TRIP:.3f} 点。"
    if latest.blocked:
        reason += "五期跳涨且三期仍在上涨，暂停。"
    elif latest.position == -1:
        reason += "分数覆盖费用，下一结算目标为空一张。"
    else:
        reason += "分数未覆盖费用，下一结算目标为空仓。"
    return dict(
        date=str(x.index[-1].date()), contract=str(x.contract.iloc[-1]),
        price=float(x.settle.iloc[-1]), winner=key, title=TITLES[key], reason=reason,
        position=int(latest.position), score=float(latest.score), blocked=bool(latest.blocked),
    )


def predict(x, root=macro.ROOT, key=None):
    """Use the supplied signal-date history, never refit or write to any trading book."""
    root = Path(root)
    report = json.loads((root / "futures-v2.json").read_bytes())
    digest = report["fitSha256"]
    if len(digest) != 64 or not set(digest).issubset("0123456789abcdef"):
        raise ValueError("Invalid VX weights id")
    weights = (root / "archive" / f"vx-forest-{digest}.json").read_bytes()
    if _digest(weights) != digest:
        raise ValueError("Frozen VX weights changed")
    frozen = json.loads(weights)
    if frozen["winner"] != report["winner"] or frozen["through"] >= str(x.index[-1].date()):
        raise ValueError("Incorrect winner or scoring before model maturity")
    key = key or report["winner"]
    f = features(x, root, with_macro=(key == "context"))
    result = _signal(x, f, key, frozen["models"])
    return dict(**result, version=report["version"])


def audit(path, db):
    """Independent, per-contract, per-side checking against the original settlements."""
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        quotes = {(d,c): p for d,c,p in conn.execute("SELECT date,contract,settle FROM quotes")}
    old = {}
    value = stress = vx.CAPITAL
    for i, row in enumerate(path.itertuples(index=False)):
        if not row.date < row.entry < row.exit:
            raise ValueError("Signal and fill sequence not causal")
        new = {row.contract: row.position} if row.position else {}
        sides = sum(abs(new.get(c,0) - old.get(c,0)) for c in new.keys() | old.keys())
        if i == len(path) - 1:
            sides += abs(row.position)
        delta = quotes[str(row.exit.date()),row.contract] - quotes[str(row.entry.date()),row.contract]
        gross = delta * 1000 * row.position
        if abs(gross - row.grossUSD) > 1e-7 or row.feesUSD != sides*53:
            raise ValueError("Mismatched VX cash flows")
        nav_next = value + gross - sides*53
        stress_next = stress + gross - sides*106
        if (abs(nav_next - value*(1+row.net)) > 1e-7 or
                abs(stress_next - stress*(1+row.stress)) > 1e-7):
            raise ValueError("Mismatched VX mark")
        value, stress, old = nav_next, stress_next, new


def _summarize(path):
    return dict(**core.describe(path, 252), exposure=float(path.position.ne(0).mean()),
                cost=float(path.feesUSD.sum()), baseDrawdown=core.stats(path.base, 252)["drawdown"])


def build(root=macro.ROOT):
    """Publish a forecast bundle and a separately versioned decision audit log."""
    root = Path(root).resolve()
    main = root / "futures.sqlite3"
    old = root / "vx-early.sqlite3"
    inputs = [main, old, root / "macro.sqlite3"]
    hashes = {p.name:_digest(p.read_bytes()) for p in inputs}
    x = futures_data.load_vx(main)
    f = features(x, root)
    initial, history = fit(f, "2020", FORWARD_DATE)
    validation = replay(f, initial, "2020", FORWARD_DATE)
    winner = core.select({k:validation[k] for k in PRIMARY}, 252)
    records, info = fit(f, FORWARD_DATE, "2100")
    test = replay(f, records, FORWARD_DATE, "2100")
    earlier = features(futures_data.load_vx(old), root)
    reverse = replay(earlier, records, "2009-06-01", "2013")
    report = core.result(winner, TITLES, validation, test, 252)
    for k, row in report["models"].items():
        path = test[k]
        diag = k not in PRIMARY
        metric = _summarize(path)
        note = "验证入选。" if k == winner else "事后归因。" if diag else "首轮对照。"
        note += f"验证回撤 {row['validation']['drawdown']:.2%}，复核持仓 {metric['exposure']:.1%}，"
        note += f"去掉最佳三个主动区间后年化差 {metric['trimmed']:+.2%}。"
        row.update(
            **{name:metric[name] for name in ("annual","drawdown","base","stress")},
            benchmark="持续空一张 VX", validationStats=_summarize(validation[k]),
            validation=row["validation"]["annual"], reverse=_summarize(reverse[k]),
            description=DESC[k], note=note, metrics=metric, diagnostic=diag,
            signal=_signal(x, f, k, records),
        )
    archive = root / "archive"
    archive.mkdir(exist_ok=True)
    bundle = _encode(dict(models=records, winner=winner, through=info["last"]))
    fit_id = _digest(bundle)
    version = _digest(_encode(dict(hashes=hashes, fit=fit_id, code=_digest(Path(__file__).read_bytes()))))[:16]
    ledger = f"vx-v2-{version}.csv"
    report.update(
        kind="futures", built=datetime.now(timezone.utc).isoformat(), version=version, fitSha256=fit_id,
        source=hashes, history=history, train=info, ledger=ledger, primary=list(PRIMARY),
        note="2024 年后行情已参与前轮研究。每张每边 53 美元，下一交易日结算模拟，未计盘中强平。",
    )
    with TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp)
        logs = []
        for phase, paths in [("reverse",reverse), ("validation",validation), ("test",test)]:
            for name, path in paths.items():
                audit(path, old if phase == "reverse" else main)
                logs.append(path.assign(phase=phase, model=name))
        pd.concat(logs, ignore_index=True).to_csv(stage / ledger, index=False, date_format="%Y-%m-%d")
        frozen = stage / f"vx-forest-{fit_id}.json"
        frozen.write_bytes(bundle)
        snapshot = stage / "futures-v2.json"
        snapshot.write_bytes(_encode(report))
        if hashes != {p.name:_digest(p.read_bytes()) for p in inputs}:
            raise ValueError("VX data changed during training")
        (stage / ledger).replace(archive / ledger)
        frozen.replace(archive / frozen.name)
        retained = archive / f"futures-v2-{version}.json"
        if not retained.exists():
            retained.write_bytes(snapshot.read_bytes())
        snapshot.replace(root / snapshot.name)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=macro.ROOT)
    args = parser.parse_args()
    result = build(args.root)
    print(result["version"], result["winner"])
    for name, row in result["models"].items():
        print(name, row["validation"], row["annual"], row["drawdown"], row["stress"], row["note"])
