"""Prespecified risk tests and event diagnostics. Metrics expressed as fractions."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .exposure_replay import CANDIDATES


def annual(nav, months):
    return float(nav ** (12/months)-1)


def interval(active):
    """Circular blocks of 21 sessions. Conditional on the assessed exposure level."""
    data = np.asarray(active)
    n = len(data)
    starts = np.random.default_rng(42).integers(n, size=(3000, (n+20)//21))
    ids = ((starts[:, :, None]+np.arange(21)) % n).reshape(3000, -1)[:, :n]
    return np.quantile(data[ids].mean(axis=1)*252, [.025, .975]).tolist()


def date(day):
    return str(day.date())


def summarize(path, full, stress, delay, matched, months):
    trough = path.drawdown.idxmin()
    peak = path.nav.loc[:trough].idxmax()
    high = max(1., path.nav.at[peak])
    recovered = path.loc[trough:].query("nav >= @high")
    exposure = path.exposure.iloc[:-1]
    ending_nav = path.nav.iloc[-1]
    return dict(
        annual=annual(ending_nav, months), cumulative=float(ending_nav-1),
        drawdown=float(path.drawdown.min()), worstDay=float(path.ret.min()),
        worstDate=date(path.ret.idxmin()), worstGap=float(path.overnight.min()),
        volatility=float(path.ret.std()*np.sqrt(252)),
        peak=date(peak) if path.nav.at[peak] >= 1 else "期初",
        trough=date(trough), recovery=date(recovered.index[0]) if len(recovered) else None,
        exposure=float(exposure.mean()), minExposure=float(exposure.min()),
        turnover=float(path.turnover.sum()), trades=int((path.turnover > 1e-10).sum()),
        cost=float(path.cost.sum()), beta=float(path.ret.cov(full.ret)/full.ret.var()),
        stressAnnual=annual(stress.nav.iloc[-1], months), stressDrawdown=float(stress.drawdown.min()),
        delayAnnual=annual(delay.nav.iloc[-1], months), delayDrawdown=float(delay.drawdown.min()),
        matchedAnnual=annual(matched.nav.iloc[-1], months), matchedDrawdown=float(matched.drawdown.min()),
        matchedExposure=float(matched.exposure.iloc[:-1].mean()),
        timingInterval=interval(path.ret-matched.ret),
        byYear={str(y): float((1+r.ret).prod()-1) for y, r in path.groupby(path.index.year)},
    )


def episode(paths, year):
    """Anchor all variants to the same full-risk peak, trough and 20-session recovery window."""
    base = paths["full"].nav
    section = base[base.index.year == year]
    trough = (section / section.cummax()).idxmin()
    peak = section.loc[:trough].idxmax()
    end = base.index[min(len(base)-1, base.index.get_loc(trough)+20)]
    results = {}
    for key, path in paths.items():
        start_i = path.index.get_loc(peak)+1
        held = path.exposure.iloc[start_i:path.index.get_loc(trough)+1]
        recovery = path.exposure.loc[trough:end].iloc[1:]
        first_cut = held[held <= .50+1e-12]
        results[key] = dict(loss=float(path.nav.at[trough]/path.nav.at[peak]-1),
                            rebound=float(path.nav.at[end]/path.nav.at[trough]-1),
                            exposure=float(held.mean()), reboundExposure=float(recovery.mean()),
                            halfDate=date(first_cut.index[0]) if len(first_cut) else None)
    return dict(year=year, peak=date(peak), trough=date(trough), end=date(end), models=results)


def select(metrics):
    scores = {key: metrics[key]["annual"] + .5*metrics[key]["drawdown"] for key in CANDIDATES}
    eligible = [key for key in CANDIDATES if metrics[key]["drawdown"] >= -.25]
    return dict(winner=max(eligible or CANDIDATES, key=scores.get), eligible=eligible, scores=scores)


def checks(stages, winner):
    valid, test = stages["validation"], stages["test"]
    a, b = valid["metrics"][winner], test["metrics"][winner]
    va, tb = valid["metrics"]["full"], test["metrics"]["full"]
    fixed = test["metrics"]["fixed"]
    gain_a = a["drawdown"]-va["drawdown"]
    gain_b = b["drawdown"]-tb["drawdown"]

    def gate(label, passed, detail):
        return {"label": label, "pass": bool(passed), "detail": detail}

    return [
        gate("两段日线最大回撤均不超过 25%", min(a["drawdown"], b["drawdown"]) >= -.25,
             f'验证 {a["drawdown"]:.2%}，复核 {b["drawdown"]:.2%}'),
        gate("两段回撤均改善，验证至少缩小 10 个百分点", gain_a >= .1 and gain_b > 0.,
             f'回撤改善幅度分别为 {gain_a*100:+.2f} 和 {gain_b*100:+.2f} 个百分点'),
        gate("两段均盈利并超过同池等权", a["annual"] > max(valid["equalAnnual"], 0)
             and b["annual"] > max(test["equalAnnual"], 0),
             f'验证 {a["annual"]:.2%} 对 {valid["equalAnnual"]:.2%}，复核 {b["annual"]:.2%} 对 {test["equalAnnual"]:.2%}'),
        gate("复核保留满仓年化的八成并超过固定 75% 仓位",
             b["annual"] >= .8*tb["annual"] and b["annual"] > fixed["annual"],
             f'复核 {b["annual"]:.2%}，满仓的八成为 {.8*tb["annual"]:.2%}，固定仓位为 {fixed["annual"]:.2%}'),
        gate("复核超过相似仓位对照且回撤不更深",
             b["annual"] > b["matchedAnnual"] and b["drawdown"] >= b["matchedDrawdown"],
             f'年化 {b["annual"]:.2%} 对 {b["matchedAnnual"]:.2%}，回撤 {b["drawdown"]:.2%} 对 {b["matchedDrawdown"]:.2%}'),
        gate("复核双倍费用后仍盈利并超过同池等权", b["stressAnnual"] > max(0, test["equalStressAnnual"]),
             f'双倍费用年化 {b["stressAnnual"]:.2%} 对 {test["equalStressAnnual"]:.2%}'),
        gate("晚一天调仓仍控制两段回撤且复核盈利",
             min(a["delayDrawdown"], b["delayDrawdown"]) >= -.25 and b["delayAnnual"] > 0,
             f'回撤 {a["delayDrawdown"]:.2%} 和 {b["delayDrawdown"]:.2%}，复核年化 {b["delayAnnual"]:.2%}'),
    ]
