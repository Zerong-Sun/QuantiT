"""AA call exit comparison from CALL_FLEX10.md. Offline inputs, CSV on stdout."""
from collections import Counter
import sys

import exchange_calendars as xc
import numpy as np
import pandas as pd

import portfolio
from quantit.research.hk_matrix.call_exit import FIXED, FLEX
from optimize import PERIODS, metrics
from signals import dataset
from study import contracts, options

POLICIES = ("fixed3", FIXED, FLEX)
COSTS = (0.015, 0.03)


def check_bars(bars):
    """Five consecutive observations in options() must be five exchange sessions."""
    calendar = xc.get_calendar("XHKG")
    for code, frame in bars.items():
        days = frame.index
        if (frame.empty or not days.is_monotonic_increasing or not days.is_unique
                or not days.equals(calendar.sessions_in_range(days[0], days[-1]).tz_localize(None))):
            raise ValueError(f"Incomplete AA warrant sessions for {code}")
        if not np.isfinite(frame.volume).all() or (frame.volume < 0).any():
            raise ValueError(f"Invalid AA warrant volume for {code}")


def replay(ds, bars, choices, policy, cost, start, end):
    if policy not in POLICIES:
        raise ValueError("Unexpected AA replay policy")
    cal = xc.get_calendar("XHKG")
    dates = cal.sessions_in_range(start, end).tz_localize(None)
    if any(not df.loc[start:end].index.equals(dates) for df in ds.values()):
        raise ValueError("Incomplete AA stock sessions")
    return portfolio.replay(ds, bars, choices, h=3, mode="turn", move=.06, ratio=1.2,
                            cost=cost, start=start, end=end, max_days=183,
                            call_policy=None if policy == "fixed3" else policy)


def summarize(nav, trades, holds, policy, cost):
    aggregate = metrics(nav, trades, holds, cost)
    calls = [t for t in trades.to_dict("records") if t["side"] == 1]
    pending = [t for t in holds if t["side"] == 1]
    indices = {str(day.date()): i for i, day in enumerate(nav.day)}
    ages = [indices[t["exit"]] - indices[t["entry"]] for t in calls]
    reasons = Counter("fixed3" if policy == "fixed3" else t["exit_reason"] for t in calls)
    if reasons.keys() - {"fixed3", "stop", "trail", "limit"}:
        raise ValueError("Missing AA call exit reason")
    realized = sum(t["pnl"] for t in calls)
    marked = sum(t["qty"] * t["mark"] * (1-cost) - t["paid"] for t in pending)
    return dict(
        **aggregate, call_buys=len(calls)+len(pending), call_closed=len(calls), call_open=len(pending),
        call_mean_days=sum(ages)/len(ages) if ages else None,
        call_days="|".join(f"{age}x{n}" for age, n in sorted(Counter(ages).items())),
        fixed3=reasons["fixed3"], stop=reasons["stop"], trail=reasons["trail"], limit=reasons["limit"],
        call_delayed=sum((a > 3 if policy == "fixed3" else
                          indices[t["exit"]] - indices[t["exit_signal"]] > 1)
                         for a, t in zip(ages, calls)),
        call_realized=realized, call_marked=marked, call_pnl=realized+marked,
    )


def main():
    ds = dataset()
    roster, bars = contracts()
    if len(ds) != 24 or len(bars) != 2182 or sum(map(len, bars.values())) != 213073:
        raise ValueError("Expected the original 24-stock, 2182-warrant, 213073-row research cache")
    check_bars(bars)
    choices = options(roster, bars)
    results = []
    for period in ("full", "validation"):
        for cost in COSTS:
            for policy in POLICIES:
                values = replay(ds, bars, choices, policy, cost, *PERIODS[period])
                results.append(dict(period=period, policy=policy, cost=cost,
                                    **summarize(*values, policy, cost)))
    pd.DataFrame(results).to_csv(sys.stdout, index=False)


if __name__ == "__main__":
    main()
