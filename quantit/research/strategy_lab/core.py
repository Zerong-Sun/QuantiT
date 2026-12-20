"""Temporal splits, penalised fits and paired net performance diagnostics."""
from __future__ import annotations

from dataclasses import dataclass
import numpy as np
import pandas as pd


@dataclass
class Ridge:
    center: pd.Series
    scale: pd.Series
    coef: pd.Series
    intercept: float

    @classmethod
    def fit(cls, x, y, weight=None, penalty=.5):
        if len(x) < 30 or not x.index.equals(y.index) or not np.isfinite(y).all():
            raise ValueError("Insufficient or misaligned labels")
        weights = np.ones(len(x)) if weight is None else np.asarray(weight)
        w = weights / weights.sum()
        mean = pd.Series(w @ x.values, index=x.columns)
        scale = pd.Series(np.sqrt(w @ (x.values - mean.values)**2), index=x.columns)
        scale = scale.mask(scale < 1e-9, 1.)
        z = ((x - mean) / scale).clip(-4, 4).values
        if not np.isfinite(z).all():
            raise ValueError("Unpriced features")
        # Unpenalised intercept, including after winsorisation.
        offset = w @ z
        z -= offset
        b = float(w @ y)
        gram = (z.T * w) @ z
        coef = np.linalg.solve(gram + penalty * np.eye(len(mean)), (z.T * w) @ (y.values - b))
        return cls(mean, scale, pd.Series(coef, index=x.columns), float(b - offset @ coef))

    def contributions(self, x):
        return ((x[self.coef.index] - self.center) / self.scale).clip(-4, 4) * self.coef

    def predict(self, x):
        parts = self.contributions(x)
        if not np.isfinite(parts.values).all():
            raise ValueError("Invalid prediction inputs")
        return parts.sum(axis=1) + self.intercept

    def record(self):
        return dict(center=self.center.to_dict(), scale=self.scale.to_dict(),
                    coef=self.coef.to_dict(), intercept=self.intercept)


def split(data, start, stop):
    """All outcomes used for fitting must precede the first signal, including validation."""
    test = data.entry.ge(start) & data.exit.lt(stop)
    if not test.any() or (data.loc[test, "date"] >= data.loc[test, "entry"]).any():
        raise ValueError("Empty window or lookahead")
    first = data.loc[test, "date"].min()
    train = data.mature.lt(first)
    if not train.any() or (train & test).any():
        raise ValueError("Invalid label maturity")
    return train, test


def annual(r, freq):
    return float(np.prod(1 + np.asarray(r)) ** (freq / len(r)) - 1)


def stats(r, freq):
    a = np.asarray(r)
    if not len(a) or not np.isfinite(a).all() or a.min() <= -1:
        raise ValueError("Invalid or insolvent path")
    nav = np.r_[1., (1 + a).cumprod()]
    return dict(total=float(nav[-1] - 1), annual=annual(a, freq),
                drawdown=float((nav / np.maximum.accumulate(nav) - 1).min()),
                worst=float(a.min()), n=len(a))


def select(validation, freq):
    """Pass ONLY validation results. Deterministic tie break by predeclared order."""
    def score(path):
        result = stats(path.net, freq)
        return result["annual"] + .5 * result["drawdown"]
    return max(validation, key=lambda k: score(validation[k]))


def describe(path, freq):
    if len(path) <= 3 or not path.date.is_monotonic_increasing or path.date.duplicated().any():
        raise ValueError("Duplicate or unsorted period")
    ans = stats(path.net, freq)
    active = (path.net - path.base).to_numpy()
    n = len(active)
    block = 6 if freq == 12 else 21
    starts = np.random.default_rng(42).integers(n, size=(3000, (n + block - 1) // block))
    idx = ((starts[:, :, None] + np.arange(block)).reshape(3000, -1)[:, :n]) % n
    lo, hi = np.quantile(active[idx].mean(axis=1) * freq, [.025, .975])
    cut = np.argsort(active)[:-3]
    ans.update(base=annual(path.base, freq), stress=annual(path.stress, freq),
               stressBase=annual(path.stressBase, freq), win=float(np.mean(active > 0)),
               turnover=float(path.turnover.sum()), low=float(lo), high=float(hi),
               trimmed=annual(path.net.iloc[cut], freq) - annual(path.base.iloc[cut], freq),
               start=str(path.entry.min().date()), end=str(path.exit.max().date()),
               worstDate=str(path.loc[path.net.idxmin(), "exit"].date()))
    return ans


def groups(path, regime):
    """Conditional observations pooled for diagnosis. No conditional compounding across gaps."""
    out = []
    for key, rows in path.groupby(regime):
        out.append(dict(label=str(key), n=len(rows), net=float(rows.net.mean()),
                        base=float(rows.base.mean()), active=float((rows.net - rows.base).mean())))
    return out


def result(key, titles, validation, paths, freq):
    ans = {}
    for name, path in paths.items():
        metrics = describe(path, freq)
        v = stats(validation[name].net, freq)
        v["score"] = v["annual"] + .5 * v["drawdown"]
        v["base"] = annual(validation[name].base, freq)
        years = [dict(year=int(year), n=len(block), net=float((1+block.net).prod()-1),
                      base=float((1+block.base).prod()-1), stress=float((1+block.stress).prod()-1))
                 for year, block in path.groupby(path.entry.dt.year)]
        series = pd.DataFrame({"date": path.exit.dt.strftime("%Y-%m-%d"),
                               "nav": (1+path.net).cumprod(), "base": (1+path.base).cumprod(),
                               "stress": (1+path.stress).cumprod()}).to_dict("records")
        series.insert(0, dict(date=metrics["start"], nav=1., base=1., stress=1.))
        regimes = groups(path, np.where(path.policy > 0, "加息", np.where(path.policy < 0, "降息", "持平")))
        ans[name] = dict(title=titles[name], validation=v, metrics=metrics, years=years,
                         regimes=regimes, series=series)
    return dict(winner=key, models=ans)


def top_terms(row, labels, limit=4):
    return [dict(term=" × ".join(labels.get(s, s) for s in k.split(":")), value=float(row[k]))
            for k in row.abs().nlargest(limit).index]
