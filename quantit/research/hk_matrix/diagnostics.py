"""Exploratory checks only. Never fed back to fitting or selection."""
import numpy as np
import pandas as pd

from .engine import SPLITS
from .models import HORIZONS, labels, mean_ic


def cross_section(fc):
    """Equal-weight daily Spearman correlation with matured next-open returns."""
    p = fc.p
    rows = []
    for split, (first, last) in SPLITS.items():
        for h in HORIZONS:
            target = labels(p.op, p.eligible, h, last).loc[first:last]
            y = target.to_numpy()
            idx = p.op.index.get_indexer(target.index)
            names = [*p.factors, *fc.learned[h]]
            x = np.stack([v[idx] for v in [*p.factors.values(), *fc.learned[h].values()]], axis=2)
            stats = mean_ic(x, y)
            rows.extend(dict(split=split, h=h, feature=name, rank_ic=v,
                             label_days=int(np.isfinite(y).any(axis=1).sum())) for name, v in zip(names, stats))
    return pd.DataFrame(rows)


def paired_effects(matrix):
    """Keep all other strategy choices fixed, including turnover schedule."""
    results = []

    def describe(split, cost, effect, a, b):
        delta = (a-b).dropna()
        results.append(dict(split=split, cost=cost, effect=effect, n=len(delta),
                            mean_delta=delta.mean(), median_delta=delta.median(),
                            positive=int((delta > 1e-10).sum()), negative=int((delta < -1e-10).sum())))

    for (split, cost), d in matrix[matrix.family != "ew"].groupby(["split", "cost"]):
        gates = d.pivot(index=["score", "h", "k"], columns="gate", values="net")
        for key in ("trend", "policy", "mood"):
            describe(split, cost, key + "-full", gates[key], gates.full)
        for family, f in d[d.family != "rule"].groupby("family"):
            scores = f.pivot(index=["gate", "h", "k"], columns="score", values="net")
            for a, b in [("fund", "price"), ("context", "fund")]:
                describe(split, cost, family+"_"+a+"-"+b, scores[family+"_"+a], scores[family+"_"+b])
    return pd.DataFrame(results)


def concentration(events):
    """Report all groups, including losses. No ex-post winner is promoted."""
    rows = []
    for (model, side, h), f in events.dropna(subset=["net_150"]).groupby(["model", "side", "h"]):
        sums = f.groupby("symbol").net_150.sum()
        most = sums.idxmax()
        rest = f[f.symbol != most]
        clean = f[~(f.entry_outside.eq(1) | f.exit_outside.eq(1))]
        # Per stock, avoid trading until after the prior exit. Retain zero recoveries.
        disjoint = []
        for _, events_by_stock in f.sort_values("day").groupby("symbol"):
            after = ""
            for row in events_by_stock.itertuples():
                if row.entry_day > after:
                    disjoint.append(row.net_150)
                    after = row.exit_day or "9999-12-31"
        rows.append(dict(model=model, side=side, h=h, n=len(f), symbols=len(sums),
                         contracts=f.contract.nunique(), days=f.day.nunique(), top_contributor=most,
                         top_count=int((f.symbol == most).sum()), top_sum=sums[most], net_sum=f.net_150.sum(),
                         without_top=rest.net_150.mean(), stress_without_top=rest.net_300.mean(),
                         disjoint_n=len(disjoint), disjoint_mean=np.mean(disjoint),
                         inside_n=len(clean), inside_mean=clean.net_150.mean()))
    return pd.DataFrame(rows)
