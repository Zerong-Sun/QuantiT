"""Frozen winner evaluation, paired controls and common-calendar bootstrap tests."""
import numpy as np
import pandas as pd

from .engine import COSTS, sorted_ids
from .models import SEED


def block_weights(n, length=20, draws=2000):
    rng = np.random.default_rng(SEED)
    starts = rng.integers(0, n, (draws, (n+length-1)//length))
    ids = (starts[:, :, None] + np.arange(length)).reshape(draws, -1)[:, :n] % n
    return np.stack([np.bincount(row, minlength=n) for row in ids])/n


def holm(p):
    order = np.argsort(p)
    adjusted = np.maximum.accumulate(np.array(p)[order] * np.arange(len(p), 0, -1))
    return np.minimum(1., adjusted[np.argsort(order)])


def baseline(name, matched=False):
    _, h, _, gate = name.split(":")
    return f"ew:{h}:0:{gate if matched else 'full'}"


def search_diagnostic(daily):
    names = [n for n in daily if not n.startswith("ew:")]
    diffs = daily[names].values - daily[[baseline(n) for n in names]].values
    mu = diffs.mean(axis=0)
    simulated = (block_weights(len(daily)) @ (diffs-mu)).max(axis=1)
    return pd.DataFrame([dict(models=len(names), distinct=len(np.unique(np.round(diffs.T, 11), axis=0)),
                              max_annual_mean=252*mu.max(), null95=252*np.quantile(simulated, .95),
                              adjusted_p=(1+(simulated >= mu.max()).sum())/(1+len(simulated)))])


def compound(r):
    return (1+r).prod()-1


def assess(lock, matrix, paths):
    review = matrix.query("split=='review' and cost==0.0025").set_index("model")
    high = matrix.query("split=='review' and cost==0.005").set_index("model")
    daily = paths[0]
    block = block_weights(len(daily))
    results, lever = [], []
    for pick in lock.itertuples():
        key = pick.model
        obs = review.loc[key]
        r, b = daily[key], daily[baseline(key)]
        mu = (r-b).mean()
        means = block @ (r-b).values
        low, upper = np.quantile(means, [.025, .975])*252
        diff = {str(y): compound(r[r.index.year == y])-compound(b[b.index.year == y]) for y in (2025, 2026)}
        months = r.index.to_period("M")
        best = ((1+r).groupby(months).prod() - (1+b).groupby(months).prod()).idxmax()
        stripped = compound(r[months != best])-compound(b[months != best])
        results.append(dict(family=pick.family, model=key, validation=pick.net,
                            valid=int(pick.valid), net=obs.net, annual=obs.annual, dd=obs.dd,
                            sharpe=obs.sharpe, ew=obs.ew, matched=obs.matched, hsi_price=obs.hsi_price,
                            active_2025=diff["2025"], active_2026=diff["2026"],
                            stressed=high.at[key, "net"], stressed_ew=high.at[key, "ew"],
                            removed=str(best), stripped=stripped, annual_mean=mu*252,
                            lo=low, hi=upper, p=(1+np.count_nonzero(means-mu >= mu))/(1+len(block))))
        for lev in (1, 2, 4):
            x = np.maximum(0, 1+lev*r.values-(lev-1)*.05/252)
            curve = np.r_[1., np.cumprod(x)]
            lever.append(dict(model=key, multiple=lev, net=curve[-1]-1,
                              dd=np.min(curve/np.maximum.accumulate(curve))-1, worst_day=x.min()-1))
    d = pd.DataFrame(results)
    d["holm"] = holm(d.p)
    checks = pd.DataFrame(dict(validation=d.valid.eq(1), profit=d.net > 0, full=d.net > d.ew,
                               matched=d.net > d.matched, y2025=d.active_2025 > 0, y2026=d.active_2026 > 0,
                               costs=d.stressed > d.stressed_ew, drawdown=d.dd >= -.25,
                               without_best=d.stripped > 0, significant=d.holm < .05))
    d["passed"] = checks.sum(axis=1)
    d["failed"] = [",".join(checks.columns[~v]) for v in checks.values]
    d["eligible"] = checks.all(axis=1).astype(int)
    return d, pd.DataFrame(lever)


def signals(fc, lock):
    rows = []
    p = fc.p
    for day in p.op.loc["2026":].index:
        i = p.op.index.get_loc(day)
        for s in lock.itertuples():
            score = fc.scores(s.h, i)[fc.names(s.h).index(s.score)]
            ok = p.eligible.values[i]
            order = sorted_ids(score, ok)[:ok.sum()]
            for side, ids in [(1, order), (-1, order[::-1])]:
                for place, k in enumerate(ids[:s.k], 1):
                    rows.append(dict(model=s.model, day=str(day.date()), symbol=p.op.columns[k],
                                     side=side, place=place, score=float(score[k])))
    return pd.DataFrame(rows)


def navs(pathsets, lock):
    names = sorted({key for m in lock.model for key in [m, baseline(m), baseline(m, True)]})
    rows = []
    for split, paths in pathsets.items():
        for rate, paths_by_name in zip(COSTS, paths):
            for key in names:
                r = paths_by_name[key]
                rows.append(pd.DataFrame(dict(split=split, model=key, cost=rate, day=r.index.strftime("%Y-%m-%d"),
                                              ret=r.values, equity=1e6*(1+r.values).cumprod())))
    return pd.concat(rows, ignore_index=True)
