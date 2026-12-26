"""Fixed families, expanding-window fits and reproducible cross-sectional ranks."""
from itertools import combinations

import numpy as np
import pandas as pd
from scipy.stats import rankdata
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge

HORIZONS = (5, 10, 20)
GATES = ("full", "trend", "policy", "mood")
SEED = 20261226
LEARNERS = ("ic", "ridge", "tree")
FEATURES = ("price", "fund", "context")


def labels(op, eligible, h, cutoff):
    """Truncate first, then shift so neither entry nor exit can reach the next year."""
    known = op.loc[:cutoff]
    moves = (known.shift(-1-h) / known.shift(-1) - 1).where(eligible.loc[known.index])
    counts = moves.count(axis=1)
    return moves.rank(axis=1).sub((counts+1)/2, axis=0).div(counts.where(counts >= 15), axis=0)


def mean_ic(x, y):
    """Equal days. An all-tied feature on a given date contributes no estimate."""
    a = rankdata(np.where(np.isfinite(y[:, :, None]), x, np.inf), axis=1).astype(np.float32)
    valid = np.isfinite(y)
    a = np.where(valid[:, :, None], a - (1+valid.sum(axis=1))[:, None, None]/2, 0)
    b = np.nan_to_num(y)
    denom = np.sqrt(np.einsum("ijk,ijk->ik", a, a) * (b*b).sum(axis=1, keepdims=True))
    cor = np.einsum("ijk,ij->ik", a, b) / np.where(denom > 0, denom, 1)
    return cor.sum(axis=0) / np.maximum((denom > 0).sum(axis=0), 1)


def design(p):
    groups = np.stack([np.mean([p.factors[f] for f in family], axis=0)
                       for family in p.groups.values()], axis=2)
    combos = [v for k in (1, 2, 3, 4, 8) for v in combinations(range(len(p.groups)), k)]
    w = np.zeros((len(combos), len(p.groups)), dtype="float32")
    names = []
    for i, ids in enumerate(combos):
        w[i, list(ids)] = 1 / len(ids)
        names.append("+".join(list(p.groups)[j] for j in ids))
    cols = list(p.factors)
    arrays = [np.stack(list(p.factors.values()), axis=2)]
    for key in p.context:
        arrays.append(groups * p.context[key].to_numpy(dtype="float32")[:, None, None])
        cols.extend(f"{name}*{key}" for name in p.groups)
    return groups, names, w, np.concatenate(arrays, axis=2), cols


def train(p, x, columns, h, year):
    cutoff = f"{year-1}-12-31"
    y = labels(p.op, p.eligible, h, cutoff).to_numpy()
    used = np.isfinite(y)
    end_i = np.flatnonzero(used.any(axis=1))[-1]
    dates = p.op.index
    pred_days = ((dates.year <= year) if year == 2024 else (dates.year == year))
    mask = p.eligible.values & pred_days[:, None]
    base, test = x[:len(y)][used], x[mask]
    weights = mean_ic(x[:len(y)], y)
    fit = dict(h=h, year=year, n=len(base), days=int(used.any(axis=1).sum()),
               last_signal=str(dates[end_i].date()), last_exit=str(dates[end_i+1+h].date()),
               first_oos=str(dates[dates.year == year][0].date()))
    scores, coeff = {}, []
    for scope, width in zip(FEATURES, [len(p.factors)-len(p.groups["fundamental"]), len(p.factors), len(columns)]):
        a, b = base[:, :width], test[:, :width]
        ic = weights[:width]
        ridge = Ridge(alpha=100).fit(a, y[used])
        trees = HistGradientBoostingRegressor(
            learning_rate=.06, max_iter=60, max_leaf_nodes=9, min_samples_leaf=120,
            early_stopping=False, random_state=SEED,
        ).fit(a, y[used])
        for kind, forecast in zip(LEARNERS, [b @ ic, ridge.predict(b), trees.predict(b)]):
            scores[kind+"_"+scope] = forecast.astype("float32")
        coeff.extend(dict(h=h, year=year, scope=scope, feature=name,
                          ic=float(v), ridge=float(r)) for name, v, r in zip(columns, ic, ridge.coef_))
    return mask, scores, fit, coeff


class Forecasts:
    def __init__(self, panel):
        self.p = panel
        self.groups, self.rules, self.w, self.x, self.columns = design(panel)
        self.learned = {h: {} for h in HORIZONS}
        self.fits, self.coef = [], []

    def fit(self, year):
        for h in HORIZONS:
            mask, pred, info, coeff = train(self.p, self.x, self.columns, h, year)
            for name, values in pred.items():
                if name not in self.learned[h]:
                    self.learned[h][name] = np.full(mask.shape, np.nan, dtype="float32")
                self.learned[h][name][mask] = values
            self.fits.append(info)
            self.coef.extend(coeff)
            print("fit", info, flush=True)

    def scores(self, h, i):
        base = self.w @ self.groups[i].T
        ml = np.stack([f[i] for f in self.learned[h].values()])
        result = np.vstack([base, ml])
        if not np.isfinite(result[:, self.p.eligible.values[i]]).all():
            raise ValueError("missing forecast")
        return result

    def names(self, h):
        return self.rules + list(self.learned[h])
