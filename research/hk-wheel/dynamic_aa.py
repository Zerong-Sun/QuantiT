"""Offline call-only Dynamic AA study. See DYNAMIC_PLAN.md for the frozen protocol."""

from dataclasses import dataclass
import hashlib
from itertools import product
import json
import numpy as np
import pandas as pd

from feeds import ROOT
from optimize import PERIODS, metrics
from portfolio import replay
from signals import dataset, signals
from study import contracts, options

PLAN = "ce3041797746e749b2ccedbf0faac586a3f290e6dcb679d353007eecd5a393b4"
COSTS = (0.005, 0.015, 0.03)
OUT = ROOT / "dynamic_results"


@dataclass(frozen=True)
class Rule:
    name: str
    h: int
    percentile: int = 0
    multiple: int = 0

    @property
    def label(self):
        if self.name == "dynamic":
            return f"p{self.percentile}_x{self.multiple}_{self.h}d"
        return f"{self.name}_{self.h}d"


def grid():
    for name, h in product(("strict", "turn"), (1, 3)):
        yield Rule(name, h)
    for p, m, h in product((40, 60, 80), (2, 4), (1, 3)):
        yield Rule("dynamic", h, p, m)


def sensitivity(stock, warrant, day):
    # Reindex before differencing. Never turn a suspension into a one-day return.
    x = stock.loc[:day].tail(16)
    y = warrant.reindex(x.index)

    def returns(f):
        price = f.close.where((f.volume > 0) & (f.close > 0))
        return np.log(price).diff()

    pairs = pd.concat([returns(x), returns(y)], axis=1, keys=["x", "y"]).dropna()
    if len(pairs) < 6 or pairs.x.var() <= 0 or pairs.y.var() <= 0:
        return len(pairs), np.nan, np.nan
    return len(pairs), pairs.x.cov(pairs.y) / pairs.x.var(), pairs.x.corr(pairs.y)


def thresholds(stock):
    past = stock.move.shift().rolling(60, min_periods=60)
    return pd.DataFrame({f"p{p}": past.quantile(p / 100) for p in (40, 60, 80)})


def qualify(frame, rule):
    if rule.name == "turn":
        return frame
    if rule.name == "strict":
        return frame[(frame.move >= 0.06) & (frame.ratio >= 1.2)]
    if rule.name != "dynamic":
        raise ValueError(rule.name)
    return frame[
        (frame.ratio >= 1)
        & (frame.move >= frame[f"p{rule.percentile}"])
        & (frame.pairs >= 6)
        & (frame.correlation >= 0.4)
        & (frame.beta > 0)
        & (frame.beta <= 15)
        & (frame.coverage_1d * np.sqrt(rule.h) >= rule.multiple)
    ]


def candidates(ds, bars, choices):
    rows = []
    dates = ds["00700"].index
    next_session = dict(zip(dates, dates[1:]))
    for t, stock in ds.items():
        floors = thresholds(stock)
        turn = signals(stock, "turn", 0, 0)
        for day in turn[turn == 1].loc[PERIODS["full"][0] : PERIODS["full"][1]].index:
            group = choices.get((day, t, 1))
            if group is None or day not in next_session:
                continue
            for a in group.itertuples(index=False):
                days_left = a.days - (next_session[day] - day).days
                if not 90 <= days_left <= 183:
                    continue
                n, beta, corr = sensitivity(stock, bars[a.code], day)
                move = stock.at[day, "move"]
                friction = max(0.03, 0.001 / a.price)
                rows.append(
                    dict(
                        signal=day,
                        entry=next_session[day],
                        **a._asdict(),
                        move=move,
                        ratio=stock.at[day, "ratio"],
                        **floors.loc[day].to_dict(),
                        pairs=n,
                        beta=beta,
                        correlation=corr,
                        friction=friction,
                        coverage_1d=move * beta / np.sqrt(5) / friction,
                    )
                )
    if not rows:
        raise ValueError("No historical call candidates; check local inputs")
    return pd.DataFrame(rows).sort_values(
        ["signal", "stock", "amount", "code"], ascending=[True, True, False, True]
    )


def grouped(frame):
    return {
        key: group
        for key, group in frame.groupby(["signal", "stock", "side"], sort=False)
    }


def eligible(results):
    base = results[results.cost == 0.015].set_index("rule")
    stress = results[results.cost == 0.03].set_index("rule")
    return base[(base.n >= 10) & (base.ex_best > 0) & (stress.pnl > 0)].index


def choose(train):
    if set(train.period) != {"train"}:
        raise ValueError("Selection accepts training results only")
    dynamic = train[train.rule.str.startswith("p")]
    passing = eligible(dynamic)
    base = dynamic[dynamic.cost == 0.015]
    pool = base[base.rule.isin(passing)] if len(passing) else base[base.n >= 5]
    if pool.empty:
        return "p60_x2_3d", False
    return pool.sort_values(["ex_best", "rule"], ascending=[False, True]).iloc[
        0
    ].rule, bool(len(passing))


def assess(results, chosen, passed):
    valid = results[results.period == "validation"]
    base = valid[valid.cost == 0.015].set_index("rule")
    row = base.loc[chosen]
    baseline = base.loc[f"strict_{int(row.h)}d"]
    checks = dict(
        training=bool(passed),
        validation=chosen in eligible(valid),
        beats_strict=bool(row.pnl > baseline.pnl),
        drawdown=bool(row.dd >= baseline.dd),
    )
    return dict(rule=chosen, checks=checks, passed=all(checks.values()))


def main():
    if hashlib.sha256((ROOT / "DYNAMIC_PLAN.md").read_bytes()).hexdigest() != PLAN:
        raise ValueError("Research protocol changed. Register a separate experiment.")
    ds = dataset()
    w, b = contracts()
    calls = w[w.side == 1]
    bars = {t: b[t] for t in calls.index}
    frame = candidates(ds, bars, options(calls, bars))
    rules = list(grid())
    pools = {r: grouped(qualify(frame, r)) for r in rules}
    rows, curves, fills, marks = [], [], [], []
    for period, (start, end) in PERIODS.items():
        for rule in rules:
            for cost in COSTS:
                # All filters are already applied to the signal-date groups.
                nav, deals, holds = replay(
                    ds,
                    bars,
                    pools[rule],
                    rule.h,
                    move=0,
                    ratio=0,
                    cost=cost,
                    start=start,
                    end=end,
                )
                details = dict(period=period, rule=rule.label, h=rule.h, cost=cost)
                rows.append(dict(**details, **metrics(nav, deals, holds, cost)))
                if cost == 0.015:
                    curves.append(nav.assign(**details))
                    if len(deals):
                        fills.append(deals.assign(**details))
                    marks.extend(dict(**details, **pos) for pos in holds)
        if period == "train":
            chosen, passed = choose(pd.DataFrame(rows))
            print("Training:", chosen, passed, flush=True)
    out = pd.DataFrame(rows)
    decision = assess(out, chosen, passed)
    decision.update(
        plan=PLAN, stocks=len(ds), calls=len(calls), candidate_rows=len(frame)
    )
    OUT.mkdir(exist_ok=True)
    out.to_csv(OUT / "summary.csv", index=False)
    pd.concat(curves).to_csv(OUT / "nav.csv", index=False)
    evidence = frame.copy()
    evidence["entry"] = evidence.entry.dt.strftime("%Y-%m-%d")
    evidence.to_csv(OUT / "candidates.csv", index=False)
    for name, parts in [("fills", fills), ("open_marks", [pd.DataFrame(marks)])]:
        table = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
        if len(table):
            table = table.merge(
                evidence[
                    [
                        "stock",
                        "code",
                        "entry",
                        "signal",
                        "move",
                        "ratio",
                        "beta",
                        "correlation",
                        "coverage_1d",
                    ]
                ],
                on=["stock", "code", "entry"],
                how="left",
                validate="many_to_one",
            )
            assert table.signal.notna().all()
        table.to_csv(OUT / (name + ".csv"), index=False)
    (OUT / "decision.json").write_text(json.dumps(decision, indent=2) + "\n")
    print(decision)
    print(
        out[
            (out.rule.isin([chosen, "strict_3d", "strict_1d", "turn_3d"]))
            & (out.cost == 0.015)
        ].to_string(index=False)
    )


if __name__ == "__main__":
    main()
