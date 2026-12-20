"""Chronological comparison of warrant portfolios. Never touches paper state."""
import pandas as pd

from feeds import ROOT
from portfolio import replay
from signals import dataset
from study import contracts, options
from wheel import CAPITAL

PERIODS = {
    "train": ("2026-06-01", "2026-10-30"),
    "validation": ("2026-11-02", "2026-12-17"),
    "full": ("2026-06-01", "2026-12-17"),
}


def configs():
    for mode in ("turn", "breakout"):
        for move, ratio in [(0.06, 1.2), (0.05, 1.0)]:
            for days in (183, 270):
                for h in (1, 3, 5):
                    yield dict(mode=mode, move=move, ratio=ratio, max_days=days, h=h)


def metrics(nav, deals, holds, cost):
    # Estimate a liquidation fee on open marks without assuming a future open.
    pnl = nav.equity.iloc[-1] - CAPITAL - cost * sum(p["qty"] * p["mark"] for p in holds)
    closed = deals.get("pnl", pd.Series(dtype=float))
    return dict(n=len(closed), win=(closed > 0).mean(), open=len(holds),
                pnl=pnl, net=pnl / CAPITAL, dd=(nav.equity / nav.equity.cummax() - 1).min(),
                ex_best=pnl - max(0, closed.max()))


def select(train):
    stress = train[train.cost == 0.03].set_index("id")
    base = train[train.cost == 0.015].set_index("id")
    eligible = base[(base.n >= 10) & (base.ex_best > 0) & (stress.pnl > 0)]
    return eligible.sort_values("ex_best", ascending=False).index[0] if len(eligible) else None


def main():
    ds = dataset()
    w, bars = contracts()
    choices = options(w, bars)
    rows, fills, curves = [], [], []
    for period, (start, end) in PERIODS.items():
        for i, cfg in enumerate(configs()):
            for cost in (0.005, 0.015, 0.03):
                nav, deals, holds = replay(ds, bars, choices, **cfg, cost=cost, start=start, end=end)
                rows.append(dict(period=period, id=i, cost=cost, **cfg,
                                 **metrics(nav, deals, holds, cost)))
                if cost == 0.015:
                    fills.append(deals.assign(period=period, id=i))
                    curves.append(nav.assign(period=period, id=i))
        if period == "train":
            chosen = select(pd.DataFrame(rows))
            print("Training choice:", chosen, flush=True)
    out = pd.DataFrame(rows)
    out["selected"] = out.id == chosen
    out.to_csv(ROOT / "comparison.csv", index=False)
    pd.concat(fills).to_csv(ROOT / "comparison_fills.csv", index=False)
    pd.concat(curves).to_csv(ROOT / "comparison_nav.csv", index=False)
    print(out[(out.id.eq(1) | out.selected) & out.cost.ge(0.015)].to_string(index=False))


if __name__ == "__main__":
    main()
