from wheel import ledger, COST
from study import contracts, options
from signals import dataset, signals
from feeds import ROOT
import pandas as pd


def replay(ds, bars, choices, h, stop=None, take=None, *, mode="turn",
           move=0.06, ratio=1.2, start="2026-06", end="2026-12-17",
           cost=COST, max_days=183, call_policy=None):
    if call_policy is not None:
        import exchange_calendars as xc
        from quantit.research.hk_matrix.call_exit import FIXED, FLEX, WINDOW
        if call_policy not in (FIXED, FLEX):
            raise ValueError("Unknown call exit policy")
        calendar = xc.get_calendar("XHKG")
    dates = ds["00700"].loc[start:end].index
    sig = {t: signals(d, mode, move, ratio) for t, d in ds.items()}
    state = {"orders": [], "holds": []}
    rows = []
    for i, day in enumerate(dates):
        prices = {
            p["code"]: bars[p["code"]].loc[day]
            for p in state["orders"] + state["holds"]
        }
        state = ledger(state, str(day.date()), prices, h, stop, take, cost=cost)
        orders = []
        if i + 1 < len(dates):
            for t in sorted(ds, key=lambda t: -ds[t].at[day, "move"]):
                if len(orders) + len(state["holds"]) >= 2:
                    break
                if any(p["stock"] == t for p in state["holds"]):
                    continue
                s = sig[t].at[day]
                group = choices.get((day, t, s))
                if group is None:
                    continue
                for a in group.itertuples():
                    if not 90 <= a.days - (dates[i + 1] - day).days <= max_days:
                        continue
                    qty = int(9000 / (a.price * (1 + cost) * a.lot)) * a.lot
                    if qty:
                        order = dict(stock=t, code=a.code, side=s, qty=qty)
                        if s == 1 and call_policy is not None:
                            deadline = calendar.session_offset(dates[i + 1], WINDOW)
                            order.update(exit_policy=call_policy, deadline=str(deadline.date()))
                        orders.append(order)
                        break
        state["orders"] = orders
        rows.append(
            dict(
                day=day,
                equity=state["equity"],
                held=len(state["holds"]),
                planned=len(orders),
            )
        )
    nav = pd.DataFrame(rows)
    deals = pd.DataFrame(state["trades"])
    return nav, deals, state["holds"]


def simulate(ds, bars, choices, h, stop, take):
    nav, deals, holds = replay(ds, bars, choices, h, stop, take)
    if h in (3, 5) and stop is None:
        nav.to_csv(ROOT / f"nav{h}.csv", index=False)
        deals.to_csv(ROOT / f"fills{h}.csv", index=False)
    return dict(
        hold=h,
        stop=stop,
        take=take,
        n=len(deals),
        open=len(holds),
        win=(deals.pnl > 0).mean(),
        net=nav.equity.iloc[-1] / 1e6 - 1,
        dd=(nav.equity / nav.equity.cummax() - 1).min(),
    )


if __name__ == "__main__":
    ds = dataset()
    w, b = contracts()
    choices = options(w, b)
    r = pd.DataFrame(
        [
            simulate(ds, b, choices, h, s, t)
            for h in (3, 5, 10)
            for s, t in [(None, None), (0.15, 0.25), (0.25, 0.4)]
        ]
    )
    r.to_csv(ROOT / "portfolio.csv", index=False)
    print(r)
