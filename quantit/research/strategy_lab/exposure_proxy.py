"""Post-selection SPY-only crisis diagnostic. No stock picks or model selection."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd

from quantit.research import equity_data
from . import exposure_replay as sim, exposure_review as review

START, END, MONTHS = "2007-07-02", "2019-12-02", 149
SOURCE = "round4/signals/SPY.json"


def recovery_target(spy: pd.Series, vol: pd.Series) -> pd.Series:
    """Raise the raw risk target to at least 75% while a two-close rebound persists."""
    if (spy.empty or not spy.index.equals(vol.index) or not spy.index.is_monotonic_increasing
            or not spy.index.is_unique or not np.isfinite(spy).all() or (spy <= 0).any()
            or not vol.between(0, 1).all()):
        raise ValueError("Invalid recovery inputs")
    average = spy.rolling(10).mean()
    above, below = spy > average, spy < average
    state = pd.Series(np.nan, index=spy.index)
    state.loc[above & above.shift(fill_value=False)] = 1.
    state.loc[below & below.shift(fill_value=False)] = 0.
    active = state.ffill().fillna(0).eq(1.)
    return vol.where(~active, vol.clip(lower=.75)).rename("recovery")


def _inputs(bars, start, end):
    """Generate close targets before aligning exactly the previous session to each open."""
    if (not bars.index.is_monotonic_increasing or not bars.index.is_unique
            or not np.isfinite(bars.values).all() or (bars <= 0).any().any()):
        raise ValueError("Invalid SPY data")
    dates = bars.loc[start:end].index
    if len(dates) < 2 or dates[0] != pd.Timestamp(start) or dates[-1] != pd.Timestamp(end):
        raise ValueError("Missing SPY endpoints")
    boundaries = bars.index[~bars.index.to_period("M").duplicated()]
    if dates[0] not in boundaries or dates[-1] not in boundaries:
        raise ValueError("Endpoints must be first trading sessions")
    order_days = dates.get_indexer(boundaries.intersection(dates))
    baskets = {int(i): np.ones(1) for i in order_days[:-1]}
    spy = bars.close.loc[:dates[-2]]
    vol20 = np.sqrt(252 * spy.pct_change(fill_method=None).pow(2).rolling(20).mean())
    vol = (.14 / vol20).clip(.1, 1.).dropna()
    signals = pd.DataFrame(dict(spy=spy.loc[vol.index], vol20=vol20.loc[vol.index], vol=vol,
                                recovery=recovery_target(spy.loc[vol.index], vol), full=1., fixed=.75))
    window = signals.iloc[-len(dates):]
    if not window.index.equals(bars.index[bars.index.get_indexer(dates) - 1]):
        raise ValueError("Missing warmup for SPY close signals")
    tape = sim.Tape(dates, window.index, bars.loc[dates, ["open"]].to_numpy(),
                    bars.loc[dates, ["close"]].to_numpy(), baskets, {}, set(), window)
    orders = window[["full", "fixed", "vol", "recovery"]].copy()
    orders.index = dates
    orders.iloc[-1] = 0.
    return tape, orders


def _metrics(path, months):
    low = path.drawdown.idxmin()
    top = path.nav.loc[:low].idxmax()
    high = max(path.nav.at[top], 1.)
    recovered = path.nav.loc[low:].ge(high)
    back = recovered.idxmax() if recovered.any() else None
    return dict(
        annual=review.annual(path.nav.iloc[-1], months), cumulative=float(path.nav.iloc[-1]-1),
        drawdown=float(path.drawdown.min()), peak=review.date(top) if path.nav.at[top] >= 1 else "期初",
        trough=review.date(low), recovery=review.date(back) if back is not None else None,
        daysFromTrough=int(path.index.get_loc(back)-path.index.get_loc(low)) if back is not None else None,
        exposure=float(path.exposure.iloc[:-1].mean()), trades=int((path.turnover > 1e-10).sum()),
        turnover=float(path.turnover.sum()), cost=float(path.cost.sum()),
        byYear={str(y): float((1+r.ret).prod()-1) for y, r in path.groupby(path.index.year)},
    )


def build(root: Path) -> dict:
    """Recheck the sealed SPY input and publish an isolated, auditable SPY-only study."""
    import exchange_calendars as xc
    from . import equity_risk as study

    root = root.expanduser().resolve()
    folder = root / "round4"
    sealed = json.loads((folder / "registration.json").read_bytes())["sources"][SOURCE]
    plan = json.loads((folder / "recovery-plan.json").read_bytes())
    if sha256(study.PLAN.with_name("EQUITY_RECOVERY_PLAN.md").read_bytes()).hexdigest() != plan["sha256"]:
        raise ValueError("Recovery diagnostic plan changed")
    payload = (root / SOURCE).read_bytes()
    if sha256(payload).hexdigest() != sealed:
        raise ValueError("SPY differs from the registered fourth-round snapshot")
    sessions = xc.get_calendar("XNYS", start="2006-12-01", end="2020-01-01").sessions_in_range(
        "2007-01-03", END
    ).tz_localize(None)
    bars = equity_data._yahoo(payload, "SPY").reindex(sessions)
    tape, orders = _inputs(bars, START, END)
    if len(tape.baskets) != MONTHS or len(tape.dates) != 3128:
        raise ValueError("Incorrect SPY trading calendar")
    paths, metrics, ledgers = {}, {}, []
    for model, targets in orders.items():
        path = paths[model] = sim.replay(tape, targets)
        sim.audit(tape, path)
        metrics[model] = _metrics(path, MONTHS)
        ledgers.append(path.assign(stage="proxy", model=model, date=tape.dates.strftime("%Y-%m-%d"),
                                   signal=tape.signals.strftime("%Y-%m-%d")))
    # With no intermediate resizing the complete full-risk NAV has a closed-form check.
    expected = np.r_[tape.closes[:-1, 0], tape.opens[-1, 0] * (1-sim.FEE)]
    expected /= tape.opens[0, 0] * (1+sim.FEE)
    np.testing.assert_allclose(paths["full"].nav, expected, rtol=0, atol=1e-10)
    result = dict(symbol="SPY", source=sealed, plan=plan["sha256"], start=START, end=END,
                  months=MONTHS, sessions=len(tape.dates), fee=sim.FEE, band=sim.BAND,
                  metrics=metrics, events=[review.episode(paths, 2008)])
    ledger = pd.concat(ledgers, ignore_index=True)
    signals = tape.values.rename_axis("date")
    result["version"] = sha256(study.encode(result) + ledger.to_csv(index=False).encode()
                               + signals.to_csv().encode()).hexdigest()[:16]
    target = folder / "proxy"
    target.mkdir(exist_ok=True)
    study.publish(target, result, ledger, signals)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=equity_data.DEFAULT_DB.parent)
    print(json.dumps(build(parser.parse_args().root), ensure_ascii=False, indent=2, allow_nan=False))
