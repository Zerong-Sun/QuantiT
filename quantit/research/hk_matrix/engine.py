"""Share-based, self-financed daily marks. Vectorize across strategies, not across time."""
import numpy as np
import pandas as pd

from .models import GATES, HORIZONS, LEARNERS
from .data import END

SPLITS = {"train": ("2021-04", "2023"), "validation": ("2024", "2024"), "review": ("2025", END)}
COSTS = (0.0025, 0.005)
COUNTS = (5, 15)


def rebalance(units, cash, px, tradable, target, rate):
    # Use actual opening marks. Frozen holdings cannot be sold to finance new buys.
    current = units * px
    equity = cash + current.sum(axis=1)
    delta = np.where(tradable, target * equity[:, None] - current, 0)
    sales = np.maximum(-delta, 0)
    buys = np.maximum(delta, 0)
    raised = sales.sum(axis=1)
    cash = cash + raised * (1-rate)
    requested = buys.sum(axis=1) * (1+rate)
    scale = np.minimum(1, cash / np.maximum(requested, 1e-15))
    bought = requested * scale / (1+rate)
    cash = cash - requested * scale
    trades = buys * scale[:, None] - sales
    units = (current + trades) / px
    if cash.min() < -1e-9 or units.min() < -1e-9:
        raise ValueError("unfunded trade")
    return units, np.maximum(cash, 0), (raised+bought)/equity, trades


def specs(fc, h):
    rows = []
    for name, n in [(name, k) for name in fc.names(h) for k in COUNTS] + [("ew", 0)]:
        kind = name.split("_")[0]
        family = kind if kind in (*LEARNERS, "ew") else "rule"
        for gate in GATES:
            rows.append(dict(model=f"{name}:{h}:{n}:{gate}", family=family, score=name, h=h, k=n, gate=gate))
    return pd.DataFrame(rows).set_index("model")


def sorted_ids(score, ok, side=1):
    return np.argsort(np.where(ok, -side*score, np.inf), axis=-1, kind="stable")


def targets(fc, i, h, exposure):
    ok = fc.p.eligible.values[i]
    ids = sorted_ids(fc.scores(h, i), ok)
    weights = np.zeros((len(ids), len(COUNTS), len(ok)))
    for j, k in enumerate(COUNTS):
        np.put_along_axis(weights[:, j], ids[:, :k], 1/k, axis=1)
    all_rows = np.vstack([weights.reshape(-1, len(ok)), ok / ok.sum()])
    return (all_rows[:, None, :] * exposure[None, :, None]).reshape(-1, len(ok))


def replay(fc, h, split, track=()):
    p = fc.p
    meta = specs(fc, h)
    n, m = len(meta), len(p.op.columns)
    dates = p.op.loc[slice(*SPLITS[split])].index
    ix = p.op.index.get_indexer(dates)
    mark = p.close.ffill().fillna(0).values
    opening = p.op.values
    gates = p.env[list(GATES)].values
    nav = np.ones((n*2, len(ix)))
    cash = np.ones(n*2)
    units = np.zeros((n*2, m))
    turnover = np.zeros(n*2)
    rate = np.repeat(COSTS, n)
    records = []
    watch = [(j, name) for j, name in enumerate(meta.index) if name in track]
    reset = pd.Timestamp("2026-01-15")
    changes = set(range(1, len(ix), h))
    if reset in dates:
        changes.add(dates.get_loc(reset))
    stops = sorted(changes) + [len(ix)]
    for j, stop in zip(stops, stops[1:]):
        i = ix[j]
        if dates[j] == reset:
            k = p.op.columns.get_loc("0011.HK")
            for pos, name in watch:
                if units[pos, k] > 0:
                    records.append(dict(model=name, signal=None, day=str(reset.date()), symbol="0011.HK",
                                        target=0., open=155., trade_hkd=-units[pos, k]*155e6,
                                        fee_hkd=0., reason="cash_event"))
            cash += units[:, k] * 155
            units[:, k] = 0
        if (j-1) % h == 0:
            target = targets(fc, i-1, h, gates[i-1])
            good = np.isfinite(opening[i]) & (opening[i] > 0)
            px = np.where(good, opening[i], mark[i-1])
            px = np.where(px > 0, px, 1.)
            units, cash, turn, trades = rebalance(units, cash, px, good, np.tile(target, (2, 1)), rate)
            turnover += turn
            for k, name in watch:
                for col in np.flatnonzero((target[k] > 0) | (np.abs(trades[k]) > 1e-12)):
                    records.append(dict(model=name, signal=str(dates[j-1].date()), day=str(dates[j].date()),
                                        symbol=p.op.columns[col], target=target[k, col],
                                        open=opening[i, col], trade_hkd=trades[k, col]*1e6,
                                        fee_hkd=abs(trades[k, col])*1e6*rate[k], reason="rebalance"))
        nav[:, j:stop] = cash[:, None] + units @ mark[ix[j:stop]].T
    last = nav[:, -1]-cash
    turnover += last/nav[:, -1]
    nav[:, -1] -= last * rate
    if not (np.isfinite(nav) & (nav > 0)).all():
        raise ValueError("invalid marks")
    reports, paths = [], []
    for j, cost in enumerate(COSTS):
        sl = slice(j*n, (j+1)*n)
        curve = nav[sl]
        ret = curve[:, 1:]/curve[:, :-1]-1
        out = meta.copy()
        out["split"] = split
        out["cost"] = cost
        out["net"] = curve[:, -1]-1
        out["annual"] = curve[:, -1]**(252/ret.shape[1])-1
        out["dd"] = (curve/np.maximum.accumulate(curve, axis=1)-1).min(axis=1)
        out["sharpe"] = ret.mean(axis=1)/ret.std(axis=1, ddof=1)*np.sqrt(252)
        out["turnover"] = turnover[sl]
        out["ew"] = out.at[f"ew:{h}:0:full", "net"]
        out["matched"] = out.gate.map(out.query("family=='ew'").set_index("gate").net)
        out["hsi_price"] = p.index.at[dates[-1], "close"]/p.index.at[dates[1], "open"]-1
        reports.append(out.reset_index())
        paths.append(pd.DataFrame(ret.T, index=dates[1:], columns=meta.index))
    return pd.concat(reports, ignore_index=True), paths, records


def simulate(fc, split, track=()):
    rows, daily, trades = zip(*(replay(fc, h, split, track) for h in HORIZONS))
    print(split, sum(len(r) for r in rows), "rows", flush=True)
    return (pd.concat(rows, ignore_index=True), [pd.concat(t, axis=1) for t in zip(*daily)],
            pd.DataFrame([row for block in trades for row in block]))


def choose(validation):
    if set(validation.split) != {"validation"}:
        raise ValueError("only validation may select")
    v = validation.query("family != 'ew'").pivot(index="model", columns="cost", values="net")
    base = validation.query("family != 'ew' and cost == 0.0025").set_index("model").copy()
    base["selection"] = base.net - base.ew + .5*base.dd - (v[COSTS[0]]-v[COSTS[1]]).clip(lower=0)
    base["valid"] = (base.net > 0) & (base.net > base.ew)
    return (base.reset_index().sort_values(["selection", "model"], ascending=[False, True])
            .drop_duplicates("family").set_index("family").loc[["rule", *LEARNERS]].reset_index())
