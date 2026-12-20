"""Peer-relative stock paths. Frozen registration, annual fits and isolated ledgers."""
from __future__ import annotations

import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from quantit.research import equity_data
from . import audit, core, equity, equity_v2, macro

PLAN = Path(__file__).resolve().parents[3] / "research" / "EQUITY_V3_PLAN.md"
FACTORS = {
    "relative": "相对趋势",
    "cohort": "参照组趋势",
    "steady": "去跳涨强度",
    "down_beta": "下跌日暴露",
    "deviation": "短期偏离",
    "pressure": "放量方向",
}
CANDIDATES = {
    "path": ("路径融合", "一半原有趋势，四分之一相对与去跳涨趋势，四分之一逐年训练的岭回归。"),
    "peers": ("同行去偏", "从路径融合得分中减去 12 只价格路径最相似股票平均得分的 70%。"),
    "guard": ("压力防守", "在同行去偏基础上，滞后 VIX 高于 25 或政策利率上调时，降低下跌日高暴露股票的排序。"),
}
CONTROLS = {
    "momentum": ("一代跳月动量", "跳过最近一月，按十二个月动量排序。"),
    "legacy": ("移除新因子", "仅用原有 19 项特征与压力交互重训，保留 75% 原趋势，移除同行及路径约束。"),
}
FIELDS = [*equity_data.FEATURES, *FACTORS]
K = 12
NEIGHBORS = [f"peer{i}" for i in range(K)]


def paths(logret, amount):
    """One month-end window with columns ordered by ticker. Peer links exclude self."""
    a = np.asarray(logret, dtype=float)
    v = np.asarray(amount, dtype=float)
    if (a.ndim != 2 or a.shape[0] != 126 or a.shape[1] <= K or v.shape != a.shape
            or np.isinf(a).any() or np.isinf(v).any() or (v < 0).any()
            or np.isfinite(a).sum(axis=0).min() < 110 or not np.isfinite(a).any(axis=1).all()):
        raise ValueError("Incomplete or invalid 126-session price window")
    a = np.where(np.isnan(a), np.nanmedian(a, axis=1, keepdims=True), a)
    market = a.mean(axis=1, keepdims=True)
    residual = a - market
    centered = residual - residual.mean(axis=0)
    scale = np.linalg.norm(centered, axis=0)
    daily = residual[:-21]
    magnitude = np.linalg.norm(daily, axis=0)
    down = market.clip(max=0.)
    vol = v[-63:]
    typical = np.nanmedian(vol, axis=0)
    if (scale.min() <= 1e-12 or magnitude.min() <= 1e-12 or (down**2).sum() <= 1e-12
            or not np.isfinite(typical).all() or typical.min() <= 0):
        raise ValueError("Degenerate return, market or volume window")
    unit = centered / scale
    corr = unit.T @ unit
    np.fill_diagonal(corr, -np.inf)
    peers = np.argsort(-corr, axis=1, kind="stable")[:, :K]
    trend = daily.sum(axis=0)
    cohort = trend[peers].mean(axis=1)
    recent = residual[-5:].sum(axis=0)
    intensity = np.minimum(5., np.nan_to_num(vol) / typical)
    return dict(
        relative=trend - cohort, cohort=cohort,
        steady=(trend - np.partition(daily, -3, axis=0)[-3:].sum(axis=0)) / magnitude,
        down_beta=(down * a).sum(axis=0) / (down**2).sum(),
        deviation=recent - recent[peers].mean(axis=1),
        pressure=(np.sign(residual[-63:]) * intensity).sum(axis=0) / intensity.sum(axis=0),
    ), peers


def expand(panel, logret, amounts):
    """Use the signal date's constituents, including past prices from before entry."""
    df = panel.sort_values(["date", "symbol"]).reset_index(drop=True)
    if (df.empty or df.duplicated(["date", "symbol"]).any()
            or not amounts.index.equals(logret.index) or not logret.index.is_monotonic_increasing
            or logret.index.has_duplicates or not logret.columns.equals(amounts.columns)
            or logret.columns.has_duplicates or not df.symbol.isin(logret.columns).all()):
        raise ValueError("Unaligned panel or price calendar")
    blocks = []
    for dt, rows in df.groupby("date", sort=True):
        end = logret.index.get_loc(dt) + 1
        window = slice(max(0, end - 126), end)
        symbols = rows.symbol.tolist()
        changes = logret.loc[:, symbols].iloc[window].to_numpy()
        amounts_used = amounts.loc[:, symbols].iloc[window].to_numpy()
        fresh, peer = paths(changes, amounts_used)
        block = pd.DataFrame(fresh, index=rows.index)
        block[NEIGHBORS] = rows.index.to_numpy()[peer]
        block["missing_returns"] = np.isnan(changes).sum(axis=0)
        block["missing_amount"] = np.isnan(amounts_used[-63:]).sum(axis=0)
        blocks.append(block)
    return df.join(pd.concat(blocks))


def inputs(root):
    import exchange_calendars as xc

    db = root / "equity.sqlite3"
    source = equity_data._read(db, "SELECT symbol, sha256 FROM sources").set_index("symbol")
    bars, _, manifest = equity_data._read_bars(root / "us-bars", equity_data.SOURCE, source.index)
    current = manifest.set_index("symbol").sha256
    if not current.sort_index().equals(source.sha256.sort_index()):
        raise ValueError("Raw daily archives changed after the original study")
    panel = equity_data.load_panel(db)
    latest = equity_data.load_latest(db).assign(ret=np.nan)
    if (not np.isfinite(panel.ret).all() or (panel.date >= panel.entry).any()
            or (panel.entry >= panel.exit).any() or latest.date.nunique() != 1
            or latest.date.min() <= panel.date.max()):
        raise ValueError("Invalid maturity dates or labels")
    full = pd.concat([panel, latest], ignore_index=True)
    sessions = xc.get_calendar("XNYS").sessions_in_range("2013-01-01", full.date.max()).tz_localize(None)
    bars = bars.reindex(sessions)
    changes = np.log(bars.xs("close", axis=1, level=1)).diff()
    df = expand(full, changes, bars.xs("amount", axis=1, level=1))
    ctx = macro.features(df.date.unique(), root)[["vix", "policy"]]
    df = df.join(ctx, on="date")
    if not np.isfinite(df[FIELDS]).all().all():
        raise ValueError("Non-finite factors")
    return df


def pressure(df):
    return df.vix.gt(25) | df.policy.gt(0)


def design(df):
    ranked = equity.ranks(df, FIELDS)
    return ranked.join(ranked.mul(pressure(df), axis=0).add_suffix("_stress"))


def fit(df, x, cutoff, columns):
    eligible = df.exit.lt(cutoff)
    train = df.loc[eligible]
    if train.date.nunique() < 36 or not np.isfinite(train.ret).all():
        raise ValueError("At least thirty-six mature training cohorts are required")
    labels = equity.ranks(train, ["ret"]).ret
    weights = 1. / train.groupby("date").symbol.transform("size")
    factors = columns + [k + "_stress" for k in columns]
    return core.Ridge.fit(x.loc[train.index, factors], labels, weights, penalty=2.)


def score(df, x, model, legacy=False):
    if not df.index.equals(x.index):
        raise ValueError("Scoring index differs from design")
    predicted = model.predict(x.loc[:, model.coef.index])
    learned = equity.ranks(df[["date", "symbol"]].assign(predicted=predicted), ["predicted"]).predicted
    prior = .50*x.mom12 + .20*x.mom6 + .15*x.high52 + .15*x.residual
    if legacy:
        return {"legacy": .75*prior + .25*learned}
    path = .50*prior + .125*(x.relative + x.steady) + .25*learned
    peers = df[NEIGHBORS].to_numpy()
    positions = df.index.get_indexer(peers.ravel()).reshape(peers.shape)
    if ((positions < 0).any() or (peers == df.index.to_numpy()[:, None]).any()
            or not (df.date.to_numpy()[positions] == df.date.to_numpy()[:, None]).all()):
        raise ValueError("A peer is outside its signal-day universe")
    relative = path - .7*path.to_numpy()[positions].mean(axis=1)
    protected = relative.where(~pressure(df), .75*relative - .25*x.down_beta)
    return {"path": path, "peers": relative, "guard": protected}


def annual(df, x, mask):
    predictions, removals, folds, fits = [], [], [], []
    for year, rows in df.loc[mask].groupby(df.entry.dt.year):
        cutoff = rows.date.min()
        train = df[df.exit < cutoff]
        folds.append(dict(year=int(year), cutoff=str(cutoff.date()), last=str(train.exit.max().date()),
                          n=len(train)))
        model = fit(df, x, cutoff, FIELDS)
        old = fit(df, x, cutoff, equity_data.FEATURES)
        fits.append(dict(year=int(year), full=model.record(), legacy=old.record()))
        xx = x.loc[rows.index]
        candidates = score(rows, xx, model)
        candidates.update(score(rows, xx, old, legacy=True))
        candidates.update(momentum=xx.mom12)
        predictions.append(pd.DataFrame(candidates))
        reduced = {}
        for k in FACTORS:
            submodel = fit(df, x, cutoff, [f for f in FIELDS if f != k])
            reduced[k] = pd.DataFrame(score(rows, xx, submodel))
        removals.append(pd.concat(reduced, axis=1))
    return pd.concat(predictions), pd.concat(removals), folds, fits


def backtest(df, scores):
    rows = df.loc[scores.index]
    if not (rows.date < rows.entry).all() or not (rows.entry < rows.exit).all():
        raise ValueError("Signal or trading date disorder")
    equal = 1 / rows.groupby("date").symbol.transform("size")
    benchmark = equity.replay(rows, equal)
    ledgers, picks = {}, []
    for key in scores:
        w = equity.target_weights(rows, scores[key])
        path = equity.replay(rows, w)
        path["base"], path["stressBase"] = benchmark.net, benchmark.stress
        ledgers[key] = path
        picks.append(rows[["date", "entry", "exit", "symbol", "sector", "ret"]].assign(
            model=key, score=scores[key], weight=w))
    return ledgers, pd.concat(picks, ignore_index=True)


def choose(ledgers):
    scores = {}
    for key in CANDIDATES:
        metrics = core.stats(ledgers[key].net, 12)
        scores[key] = metrics["annual"] + .5*metrics["drawdown"]
    return dict(winner=max(scores, key=scores.get), scores=scores)


def factor_ic(rows):
    # Rank within each month and give each cohort equal weight.
    ranks = equity.ranks(rows, [*FACTORS, "ret"])
    return pd.DataFrame({d: group[list(FACTORS)].corrwith(group.ret)
                         for d, group in ranks.groupby(rows.date)}).T.rename_axis("date")


def risk(picks):
    active = picks.weight - 1 / picks.groupby("date").symbol.transform("size")
    sectors = picks.weight.groupby([picks.date, picks.sector]).sum().unstack(fill_value=0.)
    return {
        "maxSector": float(sectors.max(axis=1).max()),
        "meanTopSector": float(sectors.max(axis=1).mean()),
        "sectorHHI": float(sectors.pow(2).sum(axis=1).mean()),
        "sectorGrossActive": (active * picks.ret).groupby(picks.sector).sum().sort_values(ascending=False).to_dict(),
    }


def _json(doc):
    return json.dumps(doc, allow_nan=False, ensure_ascii=False, separators=(",", ":"))


def _save(folder, source, df, fits, history, ledger, picks, ics, dropped, detail):
    held = picks.loc[picks.weight.gt(0), ["stage", "model", "date", "symbol", "weight"]]
    held.to_csv(folder / "weights.csv.gz", index=False, date_format="%Y-%m-%d",
                compression={"method": "gzip", "mtime": 0})
    ledger.to_csv(folder / "ledger.csv", index=False, date_format="%Y-%m-%d")
    with closing(sqlite3.connect(folder / "equity-v3.sqlite3", uri=True)) as db:
        pd.DataFrame([dict(year=r["year"], body=_json(r)) for r in fits]).to_sql("fits", db, index=False)
        df.to_sql("inputs", db, index_label="row_id")
        ics.to_sql("factor_ic", db, index=False)
        ledger.to_sql("equity_ledger", db, index=False)
        picks.to_sql("equity_inputs", db, index=False)
        dropped.to_sql("leave_one_out", db, index=False)
        db.execute("CREATE UNIQUE INDEX tick ON inputs(date,symbol)")
        db.execute("CREATE UNIQUE INDEX pick ON equity_inputs(stage,model,date,symbol)")
        db.execute("ATTACH DATABASE ? AS source", (source.as_uri() + "?mode=ro",))
        audit.cross_check(db, "equity", history)
        db.commit()
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("Invalid equity-v3 database")
    (folder / "diagnostics.json").write_text(_json(detail), encoding="utf-8")


def _run(root, df, hashes, target, folder):
    x = design(df)
    ledgers, removals, fits, folds, ics, selections = {}, {}, [], [], {}, {}
    masks = {"validation": df.entry.ge("2020-01-01") & df.exit.lt("2024-01-01"),
             "test": df.entry.ge("2024-01-01") & df.ret.notna()}
    for stage, mask in masks.items():
        pred, reduced, years, models = annual(df, x, mask)
        ledgers[stage], selections[stage] = backtest(df, pred)
        ics[stage] = factor_ic(df.loc[mask])
        if not np.isfinite(ics[stage].to_numpy()).all():
            raise ValueError("Incomplete IC history")
        folds.extend(years)
        fits.extend(models)
        removals[stage] = reduced
        if stage == "validation":
            choice = choose(ledgers[stage])
            winner = choice["winner"]
            version = sha256(_json([hashes, choice, models]).encode()).hexdigest()[:16]
            choice.update(version=version, sources=hashes, folds=years)
            lock = target / f"validation-{version}.json"
            frozen = _json(choice)
            if lock.exists() and lock.read_text() != frozen:
                raise ValueError("Frozen validation choice differs")
            if not lock.exists():
                with lock.open("x", encoding="utf8") as fh:
                    fh.write(frozen)
            print("Validation frozen", winner, version, choice["scores"], flush=True)

    ablated = []
    for stage, scores in removals.items():
        leave, _ = backtest(df, scores.xs(winner, axis=1, level=1))
        for k, path in leave.items():
            ablated.append(path.assign(omitted=k, stage=stage))
    dropped = pd.concat(ablated, ignore_index=True)
    picks = pd.concat([p.assign(stage=stage) for stage, p in selections.items()], ignore_index=True)
    ledger = pd.concat([p.assign(stage=s, model=k) for s, models in ledgers.items()
                        for k, p in models.items()], ignore_index=True)
    labels = {**CANDIDATES, **CONTROLS}
    titles = {k: t[0] for k,t in labels.items()}
    history = core.result(winner, titles, ledgers["validation"], ledgers["test"], 12)
    for k, m in history["models"].items():
        m["risk"] = {s: risk(p[p.model == k]) for s, p in selections.items()}
        gaps = root / "equity.differences.csv"
        if gaps.exists():
            m["alternative"] = equity.sensitivity(df, picks, pd.read_csv(gaps, parse_dates=["entry", "exit"]), k)
    ic_rows = pd.concat([v.reset_index().assign(stage=s) for s, v in ics.items()], ignore_index=True)
    detail = dict(history, folds=folds, version=version, sources=hashes,
                  reduced={s: {k: core.describe(ledger, 12)
                               for k, ledger in sub.groupby("omitted")}
                           for s, sub in dropped.groupby("stage")})
    last = df[df.ret.isna()]
    if last.entry.dt.year.nunique() != 1 or last.entry.dt.year.iloc[0] != folds[-1]["year"]:
        raise ValueError("Unexpected pending signal cohort")
    frozen = fits[-1]["full"]
    model = core.Ridge(pd.Series(frozen["center"]), pd.Series(frozen["scale"]),
                       pd.Series(frozen["coef"]), frozen["intercept"])
    pending = score(last, x.loc[last.index], model)[winner]
    last[["date", "entry", "symbol", "sector"]].assign(
        model=winner, score=pending, weight=equity.target_weights(last, pending)
    ).to_csv(folder / "pending.csv", index=False, date_format="%Y-%m-%d")
    _save(folder, root / "equity.sqlite3", df, fits, history, ledger, picks, ic_rows, dropped, detail)
    doc = dict(kind="equity", version=version, winner=winner, folds=folds, sources=hashes,
               models={k: dict(title=title, description=desc, role="candidate" if k in CANDIDATES
                               else "control" if k == "momentum" else "ablation")
                       for k, (title, desc) in labels.items()},
               factors=[dict(key=k, title=v, **{s: float(table[k].mean()) for s, table in ics.items()})
                        for k,v in FACTORS.items()],
               note="可得历史成分覆盖有限。同行按历史收益相关性确定，静态行业只用于事后归因。复核样本已被前轮观察。")
    (folder / "study.json").write_text(_json(doc), encoding="utf-8")
    return doc


def build(root=macro.ROOT):
    from threadpoolctl import threadpool_limits

    root = Path(root).expanduser().resolve()
    target = root / "round3/equity"
    target.mkdir(parents=True, exist_ok=True)
    sources = [root / "equity.sqlite3", root / "macro.sqlite3", PLAN, Path(__file__)]
    if (root / "equity.differences.csv").exists():
        sources.append(root / "equity.differences.csv")

    def hashes():
        return {f.name: sha256(f.read_bytes()).hexdigest() for f in sources}

    initial = hashes()
    with threadpool_limits(limits=1), TemporaryDirectory(dir=target) as work:
        panel = inputs(root)
        folder = Path(work)
        result = _run(root, panel, initial, target, folder)
        if initial != hashes():
            raise ValueError("Source or registration changed while running")
        for f in sorted(folder.iterdir(), key=lambda file: file.name == "study.json"):
            f.replace(target / f.name)
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=macro.ROOT)
    doc = build(parser.parse_args().root)
    print(doc["version"], doc["winner"])
