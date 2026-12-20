from feeds import CACHE, ROOT
from signals import dataset, signals
import numpy as np
import pandas as pd


def contracts():
    w = pd.read_csv(
        ROOT / "contracts.csv",
        dtype={"code": str, "stock": str},
        parse_dates=["expiry"],
    ).set_index("code")
    bars = {}
    for code in w.index:
        file = CACHE / f"daily{code}.csv"
        if file.exists():
            f = pd.read_csv(file, index_col=0, parse_dates=True)
            bars[code] = f.loc[:"2026-12-17"]
    return w.loc[list(bars)], bars


def liquid(b):
    amt = b.close * b.volume
    return (
        (b.close >= 0.08)
        & (amt >= 500000)
        & (amt.rolling(5).median() >= 200000)
        & (b.volume.rolling(5).min() > 0)
    )


def options(w, bars):
    rows = []
    for code, b in bars.items():
        a = b.loc[liquid(b)]
        if a.empty:
            continue
        c = w.loc[code]
        rows.append(
            pd.DataFrame(
                dict(
                    code=code,
                    stock=c.stock,
                    side=c.side,
                    lot=c.lot,
                    days=(c.expiry - a.index).days,
                    amount=a.close * a.volume,
                    price=a.close,
                )
            )
        )
    z = pd.concat(rows).rename_axis("day").reset_index()
    return {
        k: v.sort_values(["amount", "code"], ascending=[False, True])
        for k, v in z.groupby(["day", "stock", "side"])
    }


def events(ds, bars, choices, mode, move, ratio, lo, hi):
    rows = []
    for t, d in ds.items():
        side = signals(d, mode, move, ratio)
        for day, s in side[side != 0].loc["2026-06":].items():
            group = choices.get((day, t, s))
            if group is None:
                continue
            offset = (
                (d.index[i + 1] - day).days
                if (i := d.index.get_loc(day)) + 1 < len(d)
                else 0
            )
            group = group[
                (group.days - offset).between(lo, hi)
                & (group.lot * group.price <= 10000)
            ]
            if group.empty:
                continue
            a = group.iloc[0]
            i = d.index.get_loc(day)
            if i + 1 >= len(d):
                continue
            b = bars[a.code].reindex(d.index)
            buy = b.iloc[i + 1]
            if not buy.volume > 0 or not buy.open > 0:
                continue
            for hold in (3, 5, 10):
                k = i + 1 + hold
                if k >= len(d):
                    continue
                end = k
                while end < len(d) and not (
                    b.volume.iloc[end] > 0 and b.open.iloc[end] > 0
                ):
                    end += 1
                missing = end == len(d)
                price = 0 if missing else b.open.iloc[end]
                rows.append(
                    dict(
                        day=day,
                        stock=t,
                        side=s,
                        code=a.code,
                        dte=a.days - offset,
                        hold=hold,
                        entry=d.index[i + 1],
                        buy=buy.open,
                        exit=None if missing else d.index[end],
                        sell=price,
                        delayed=end != k,
                        unfilled=missing,
                        raw=price / buy.open - 1,
                        stock_ret=s * (d.open.iloc[k] / d.open.iloc[i + 1] - 1),
                    )
                )
    return pd.DataFrame(rows)


def trend(ds):
    rows = []
    for t, d in ds.items():
        for h in (20, 60):
            for dt, v in (
                (d.open.shift(-h - 1) / d.open.shift(-1) - 1)
                .iloc[140::h]
                .dropna()
                .items()
            ):
                rows.append((t, dt, h, d.at[dt, "longtrend"], v))
    pd.DataFrame(rows, columns="stock day hold trend ret".split()).to_csv(
        ROOT / "trend.csv", index=False
    )


if __name__ == "__main__":
    ds = dataset()
    trend(ds)
    w, b = contracts()
    print(len(w), sum(map(len, b.values())), flush=True)
    choices = options(w, b)
    out = []
    for lo, hi in [(90, 183), (184, 270), (45, 89)]:
        for mode, move, ratio in [
            ("early", 0.05, 1.0),
            ("turn", 0.06, 1.2),
            ("breakout", 0.05, 1.0),
            ("turn", 0.05, 1.0),
        ]:
            ev = events(ds, b, choices, mode, move, ratio, lo, hi)
            if len(ev):
                out.append(ev.assign(mode=mode, move=move, lower=lo))
    x = pd.concat(out)
    x.to_csv(ROOT / "trades.csv", index=False)
    parts = []
    for fee in [0.005, 0.015, 0.03]:
        x["net"] = (1 + x.raw) * (1 - fee) / (1 + fee) - 1
        x["hit"] = x.net > 0
        stats = (
            x.groupby(["mode", "move", "lower", "hold"])
            .agg(
                n=("net", "size"),
                avg=("net", "mean"),
                median=("net", "median"),
                win=("hit", "mean"),
                worst=("net", "min"),
                delayed=("delayed", "sum"),
                missing=("unfilled", "sum"),
                stock=("stock_ret", "mean"),
            )
            .assign(cost=fee)
        )
        parts.append(stats)
    pd.concat(parts).to_csv(ROOT / "summary.csv")
    print(parts[1].xs(90, level="lower").round(3).to_string())
