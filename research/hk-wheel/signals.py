"""Hourly confirmation of the V2 turning point, plus a breakout comparator."""

import numpy as np
import pandas as pd
from scipy.signal import savgol_coeffs
from feeds import CACHE, SYMS


def features(f):
    f = f.sort_index()
    g = f.groupby(f.index.normalize())
    d = g.agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    )
    c = d.close
    log = np.log(c)

    def sg(k):
        w = savgol_coeffs(11, 2, deriv=k, pos=10, use="dot")
        return log.rolling(11).apply(lambda x: x @ w, raw=True)

    slope = sg(1)
    d["z"] = (c - c.rolling(60).mean()) / c.rolling(60).std()
    # Realized volatility includes gaps, but does not extrapolate partial days.
    r = np.log(f.close).diff()
    rv = r.pow(2).groupby(f.index.normalize()).sum()
    d["move"] = np.sqrt(rv.rolling(3).mean() * 5)
    d["ratio"] = d.move / np.sqrt(rv.shift(3).rolling(20).mean() * 5)
    d["last"] = g.close.last() / g.close.apply(lambda x: x.iloc[-min(len(x), 4)]) - 1
    loc = (c - d.low) / (d.high - d.low).replace(0, np.nan)
    d["turn"] = 0
    d["early"] = 0
    d["breakout"] = 0
    for s in [1, -1]:
        confirm = (s * d["last"] > 0) & (s * (loc - 0.5) >= 0.1)
        stretch = (s * d.z <= -1) & (s * (c - c.shift().rolling(20).mean()) < 0)
        early = (
            stretch
            & (s * slope < 0)
            & (s * sg(2) > 0)
            & (s * slope.diff() > 0)
            & (s * slope.diff().shift() > 0)
        )
        d.loc[early & confirm, "early"] = s
        d.loc[(s * d.z.shift() <= -1) & (s * c.diff() > 0) & confirm, "turn"] = s
        d.loc[
            (s * (c - (d.high if s == 1 else d.low).shift()) > 0) & confirm, "breakout"
        ] = s
    d["ok"] = (
        (g.size() >= 5)
        & (d.volume * c >= 1e8)
        & (log.diff().abs().rolling(21).max() < 0.25)
    )
    d["longtrend"] = (c > c.rolling(120).mean()) & (c.rolling(60).mean().diff(20) > 0)
    return d


def signals(d, mode="turn", move=0.05, ratio=1.0):
    return d[mode].where(d.ok & (d.move >= move) & (d.ratio >= ratio), 0)


def dataset():
    ds = {}
    for t in SYMS.values():
        f = pd.read_csv(CACHE / f"hourly{t}.csv", index_col=0, parse_dates=True)
        ds[t] = features(f)
    return ds


if __name__ == "__main__":
    ds = dataset()
    rows = []
    for t, d in ds.items():
        for mode in ("early", "turn", "breakout"):
            for vol in (0.04, 0.05, 0.06):
                for ratio in (1.0, 1.2):
                    side = signals(d, mode, vol, ratio)
                    for h in (3, 5, 10):
                        ret = side * (d.open.shift(-h - 1) / d.open.shift(-1) - 1)
                        end = d.index.to_series().shift(-h - 1)
                        for start, stop in [
                            ("2025-01", "2025-12-31"),
                            ("2026-01", "2026-06-30"),
                            ("2026-07", "2026-12-17"),
                        ]:
                            y = ret[(side != 0) & (ret.index >= start) & (end <= stop)]
                            rows.extend(
                                (start, t, mode, vol, ratio, h, k, v)
                                for k, v in y.items()
                            )
    x = pd.DataFrame(rows, columns="period stock mode move ratio hold day ret".split())
    x["hit"] = x.ret > 0
    x["big"] = x.ret >= 0.03
    z = x.groupby(["period", "mode", "move", "ratio", "hold"]).agg(
        n=("ret", "size"), avg=("ret", "mean"), hit=("hit", "mean"), big=("big", "mean")
    )
    z.to_csv("hourly_grid.csv")
    print(z.xs((0.05, 1.0, 5), level=("move", "ratio", "hold")))
    print(z.loc["2025-01"].query("n>=60").nlargest(6, "avg"))
