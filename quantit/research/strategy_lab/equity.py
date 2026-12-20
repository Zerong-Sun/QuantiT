"""Long-only monthly cross-sectional ranking, trained on matured cohort ranks."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import core, macro

TITLES = {"momentum": "跳月动量", "micro": "微观多因子", "macro": "微观 × 宏观与风格"}
COST = .001


def ranks(frame, fields):
    # Transform a single month's ranks into centred scores with comparable dispersion.
    group = frame.groupby("date")
    raw = group[fields].rank()
    n = group.symbol.transform("size")
    return raw.sub((n+1)/2, axis=0).div(n, axis=0) * np.sqrt(12)


def interactions(ranked, context, train, dates):
    # Fit macro state only on distinct training dates. No future macro observations.
    hist = context[train].groupby(dates[train]).first()
    mean, std = hist.mean(), hist.std().clip(lower=1e-6)
    state = ((context - mean) / std).clip(-3, 3)
    terms = [ranked]
    for name in context:
        terms.append(ranked.mul(state[name], axis=0).add_suffix(":" + name))
    return pd.concat(terms, axis=1), {"mean": mean.to_dict(), "std": std.to_dict()}


def target_weights(df, score):
    if not score.index.equals(df.index) or not np.isfinite(score).all():
        raise ValueError("Missing scores or mismatched rows")
    # Input is sorted by symbol so first is a deterministic tie break.
    group = score.groupby(df.date)
    count = np.ceil(group.transform("size") / 5)
    return group.rank(method="first", ascending=False).le(count).astype(float) / count


def replay(df, weights):
    if not df.index.equals(weights.index) or not np.isfinite(df.ret).all() or (df.ret <= -1).any():
        raise ValueError("Missing stock outcome or misaligned weights")
    old = pd.Series(dtype=float)
    rows = []
    for dt, part in df.groupby("date", sort=True):
        if rows and rows[-1]["exit"] != part.entry.iloc[0]:
            raise ValueError("Non-contiguous holding dates")
        w = weights.loc[part.index].set_axis(part.symbol)
        if not np.isclose(w.sum(), 1.) or w.min() < 0 or w.index.has_duplicates:
            raise ValueError("Invalid target weights")
        turnover = float(w.sub(old, fill_value=0).abs().sum())
        marked = w * (1 + part.set_index("symbol").ret)
        value = float(marked.sum())
        old = marked / value
        rows.append(dict(date=dt, entry=part.entry.iloc[0], exit=part.exit.iloc[0],
                         gross=value-1, turnover=turnover, names=int(w.gt(0).sum()),
                         eligible=len(part), policy=part.policy.iloc[0]))
    path = pd.DataFrame(rows)
    for key, fee in [("net", COST), ("stress", 2*COST)]:
        value = (1 - fee*path.turnover) * (1 + path.gross)
        value.iloc[-1] *= 1 - fee
        path[key] = value - 1
    path.loc[path.index[-1], "turnover"] += 1.
    return path


def fit_period(df, fields, momentum, start, stop):
    train, test = core.split(df, start, stop)
    x = ranks(df, fields)
    context = df[list(macro.LABELS)]
    full, scaler = interactions(x, context, train, df.date)
    y = ranks(df[train], ["ret"]).ret
    # Each historical month contributes the same total mass, regardless of universe size.
    w = 1 / df[train].groupby("date").symbol.transform("size")
    rows = df[test]
    equal = 1 / rows.groupby("date").symbol.transform("size")
    benchmark = replay(rows, equal)
    fits, paths, decisions = {}, {}, []
    for key in TITLES:
        if key == "momentum":
            terms = x[[momentum]]
        else:
            predictors = x if key == "micro" else full
            model = core.Ridge.fit(predictors[train], y, w, penalty=1. if key == "micro" else 4.)
            fits[key] = model
            terms = model.contributions(predictors)
        score = terms.sum(axis=1)
        if key != "momentum":
            score += fits[key].intercept
        weight = target_weights(df, score)
        path = replay(rows, weight[test])
        path["base"], path["stressBase"] = benchmark.net, benchmark.stress
        paths[key] = path
        chosen = (test | df.ret.isna()) if start == "2024-01-01" else test
        decisions.append(df.loc[chosen, ["date", "symbol", "sector", "ret"]].assign(
            model=key, score=score[chosen], weight=weight[chosen]))
    return paths, fits, scaler, train, test, pd.concat(decisions, ignore_index=True)


def study(panel, latest, fields, labels, momentum, root):
    latest = latest.assign(ret=latest.ret.astype(float), exit=pd.NaT)
    df = pd.concat([panel, latest], ignore_index=True).sort_values(["date", "symbol"]).reset_index(drop=True)
    if (panel.ret.isna().any() or latest.ret.notna().any() or latest.date.nunique() != 1
            or latest.date.min() <= panel.date.max() or df.duplicated(["date", "symbol"]).any()
            or (panel.entry >= panel.exit).any() or (panel.date >= panel.entry).any()
            or not np.isfinite(df[fields].to_numpy()).all()):
        raise ValueError("Equity snapshot failed point-in-time checks")
    df["mature"] = df.exit
    df = df.join(macro.features(df.date.unique(), root), on="date")
    validation, early, early_scaler, _, _, first = fit_period(df, fields, momentum, "2020-01-01", "2024-01-01")
    winner = core.select(validation, 12)
    paths, fits, scaler, train, test, decisions = fit_period(df, fields, momentum, "2024-01-01", "2100-01-01")
    out = core.result(winner, TITLES, validation, paths, 12)
    out["train"] = dict(start=df.date[train].min(), through=df.exit[train].max(),
                        periods=int(df.date[train].nunique()), samples=int(train.sum()))
    x = ranks(df, fields)
    y = ranks(df[test | train], ["ret"]).ret
    def monthly_ic(mask):
        return pd.DataFrame([g.corrwith(y.loc[g.index]) for _, g in x[mask].groupby(df.date[mask])]).mean()
    before, after = monthly_ic(train), monthly_ic(test)
    out["factors"] = [dict(name=labels[k], key=k, train=float(before[k]), test=float(after[k]),
                            coef=float(fits["micro"].coef[k])) for k in fields]
    expanded, _ = interactions(x, df[list(macro.LABELS)], train, df.date)
    signal = df.ret.isna()
    names = {**labels, **macro.LABELS}
    last = df[signal]
    for key, model in out["models"].items():
        picks = decisions[(decisions.model == key) & decisions.ret.isna() & decisions.weight.gt(0)]
        if key == "momentum":
            explanation = x.loc[signal, [momentum]]
        else:
            explanation = fits[key].contributions(expanded.loc[signal])
        explanation.index = last.symbol
        holdings = []
        for row in picks.sort_values("score", ascending=False).itertuples():
            holdings.append(dict(symbol=row.symbol, sector=row.sector, score=row.score,
                                 weight=row.weight, terms=core.top_terms(explanation.loc[row.symbol], names, 3)))
        model["signal"] = dict(date=last.date.iloc[0], entry=last.entry.iloc[0],
                               count=len(last), holdings=holdings)
        joined = decisions[(decisions.model == key) & decisions.ret.notna()].copy()
        joined["active"] = (joined.weight - 1 / joined.groupby("date").symbol.transform("size")) * joined.ret
        sector = joined.groupby("sector").active.sum().sort_values(ascending=False)
        model["sectors"] = [dict(name=k, active=float(v)) for k,v in sector.items()]
    out["context"] = last.iloc[0][list(macro.LABELS)].to_dict()
    out["coverage"] = dict(rows=len(panel), symbols=panel.symbol.nunique(), months=panel.date.nunique(),
                           first=panel.date.min(), last=panel.exit.max(), signal=last.date.iloc[0])
    artifacts = dict(early=early, frozen=fits, scale=dict(early=early_scaler, frozen=scaler))
    records = pd.concat([first.assign(stage="validation"), decisions.assign(stage="test")])
    return out, validation, paths, artifacts, records


def sensitivity(panel, decisions, discrepancies, model):
    """Replace disputed labels only. Weights remain frozen and both paths pay costs."""
    picks = decisions.loc[(decisions.model == model) & (decisions.stage == "test") & decisions.ret.notna()]
    data = picks[["symbol", "date", "weight"]].merge(
        panel[["symbol", "date", "entry", "exit", "ret"]], on=["symbol", "date"],
        validate="one_to_one", how="left").merge(discrepancies, on=["symbol", "entry", "exit"],
        validate="one_to_one", how="left", suffixes=("", "_prior"))
    disputed = data.sina.notna()
    if not np.allclose(data.ret[disputed], data.ret_prior[disputed]):
        raise ValueError("Cross-check file and stock data differ")
    data["ret"] = data.sina.fillna(data.ret)
    data["policy"] = 0.
    simulated = replay(data, data.weight)
    base = replay(data, 1/data.groupby("date").symbol.transform("size"))
    return dict(swaps=int(disputed.sum()), held=int((disputed & data.weight.gt(0)).sum()),
                annual=core.annual(simulated.net, 12), base=core.annual(base.net, 12))
