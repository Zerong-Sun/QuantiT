"""Signal-level warrant transfer test. No account, position sizing or broker access."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import numpy as np
import pandas as pd

ROSTER = Path(__file__).resolve().parents[3] / "research/hk-wheel/contracts.csv"
START = pd.Timestamp("2026-06-01")
END = pd.Timestamp("2026-12-11")
COSTS = (0.005, 0.015, 0.03)
HOLDS = (1, 3, 5)


def _load(folder, sessions):
    source = ROSTER.read_bytes()
    roster = pd.read_csv(BytesIO(source), dtype={"stock": str, "code": str})
    roster = roster.sort_values("code").reset_index(drop=True)
    if not roster.code.is_unique or not roster.side.isin([1, -1]).all():
        raise ValueError("invalid HK warrant roster")
    roster["symbol"] = roster.stock.str[1:] + ".HK"
    roster["roster_sha256"] = sha256(source).hexdigest()
    evidence = []
    bars = np.full((len(sessions), len(roster), 3), np.nan)
    for j, code in enumerate(roster.code):
        file = folder / f"daily{code}.csv"
        if not file.is_file():
            evidence.append((0, None, None, None))
            continue
        data = file.read_bytes()
        frame = pd.read_csv(BytesIO(data), index_col="day", parse_dates=["day"],
                            usecols=["day", "open", "close", "volume"])
        if not frame.index.is_unique or not frame.index.is_monotonic_increasing:
            raise ValueError(f"invalid daily dates for {code}")
        frame = frame.loc[:sessions[-1]]
        first = str(frame.index[0].date()) if len(frame) else None
        last = str(frame.index[-1].date()) if len(frame) else None
        evidence.append((len(frame), first, last, sha256(data).hexdigest()))
        bars[:, j, :] = frame.reindex(sessions)[["open", "close", "volume"]].to_numpy(float)
    roster[["rows", "first_day", "last_day", "file_sha256"]] = pd.DataFrame(evidence)
    if not roster.rows.sum():
        raise ValueError("missing historical HK warrant daily files")
    bars[~np.isfinite(bars) | (bars <= 0)] = np.nan
    # A zero-volume open is not an available execution price. The full-day
    # volume is only a retrospective feasibility check, never a ranking input.
    op, close, volume = (bars[:, :, j] for j in range(3))
    return roster, np.where(np.isfinite(volume), op, np.nan), close, close * volume


def _choose(roster, sessions, close, amount):
    # Reindex onto the exchange calendar before the rolling median. A missing
    # session must break the five-day streak, just like a zero-volume session.
    median = pd.DataFrame(amount).rolling(5, min_periods=5).median().to_numpy()
    expiry = pd.to_datetime(roster.expiry).to_numpy(dtype="datetime64[D]")
    dte = (expiry[None, :] - sessions[1:].to_numpy(dtype="datetime64[D]")[:, None]).astype(int)
    valid = ((dte >= 90) & (dte <= 183) & (close[:-1] >= 0.08)
             & (amount[:-1] >= 5e5) & (median[:-1] >= 2e5))
    choices = {}
    symbols, sides = roster.symbol.to_numpy(), roster.side.to_numpy()
    for i, j in zip(*np.nonzero(valid)):
        key = i, symbols[j], sides[j]
        # The roster is already sorted by code, so keep the first tie.
        if key not in choices or amount[i, j] > amount[i, choices[key]]:
            choices[key] = j
    return choices, dte, median


def _events(signals, sessions, stock_op, roster, op, close, amount):
    choices, dte, median = _choose(roster, sessions, close, amount)
    pool = set(roster.symbol)
    dates = sessions.strftime("%Y-%m-%d").tolist()
    codes = roster.code.to_list()
    values = stock_op.reindex(index=sessions, columns=sorted(pool)).to_dict("list")
    for signal in signals.itertuples(index=False):
        symbol, side = signal.symbol, signal.side
        i = sessions.get_loc(signal.day)
        entry = i + 1
        j = choices.get((i, symbol, side))
        base = dict(model=signal.model, day=dates[i], symbol=symbol, side=side,
                    in_pool=symbol in pool, entry=dates[entry] if entry < len(dates) else None,
                    code=None, dte=None, amount=None, median5=None, price=None)
        if j is not None:
            base.update(code=codes[j], dte=dte[i, j], amount=amount[i, j],
                        median5=median[i, j], price=close[i, j])
        for hold in HOLDS:
            due = entry + hold
            row = dict(base, hold=hold, due=dates[due] if due < len(dates) else None,
                       buy=None, exit=None, sell=None, delay=None, raw=None, stock_ret=None)
            if due >= len(dates):
                yield dict(row, status="tail")
                continue
            if j is None:
                yield dict(row, status="no_match" if symbol in pool else "outside_pool")
                continue
            if not np.isfinite(op[entry, j]):
                # Do not substitute a different contract using the next open.
                yield dict(row, status="no_entry")
                continue
            row["buy"] = op[entry, j]
            end = due
            while end < len(dates) and not np.isfinite(op[end, j]):
                end += 1
            if end == len(dates):
                # A matured but unexitable trade is a zero-recovery stress.
                # There is no same-date stock comparison for this observation.
                yield dict(row, status="unfilled", sell=0., raw=-1.)
                continue
            start_px, end_px = values[symbol][entry], values[symbol][end]
            if 0 < start_px < np.inf and 0 < end_px < np.inf:
                row["stock_ret"] = side * (end_px / start_px - 1)
            yield dict(row, status="exited", exit=dates[end], delay=end-due,
                       sell=op[end, j], raw=op[end, j] / op[entry, j] - 1)


def _summarize(events):
    x = events.copy()
    mature = x.due.notna()
    x["mature"] = mature
    x["in_pool"] &= mature
    x["matched"] = mature & x.code.notna()
    x["entered"] = x.buy.notna()
    x["delayed"] = x.delay.gt(0)
    x["unfilled"] = x.status.eq("unfilled")
    x["hit"] = x.net.gt(0).where(x.net.notna())
    x["paired"] = x.net.where(x.stock_ret.notna())
    return x.groupby(["model", "side", "hold", "cost"], as_index=False).agg(
        signals=("day", "size"), mature=("mature", "sum"), in_pool=("in_pool", "sum"),
        matched=("matched", "sum"), entered=("entered", "sum"), n=("net", "count"),
        delayed=("delayed", "sum"), unfilled=("unfilled", "sum"),
        avg=("net", "mean"), median=("net", "median"), win=("hit", "mean"),
        stock_n=("stock_ret", "count"), stock_avg=("stock_ret", "mean"),
        paired_avg=("paired", "mean"),
    )


def run(root, signals, op, close):
    """Evaluate the frozen daily rank tails on warrant opens, in HKD.

    Each row is one hypothetical signal, with no cross-signal capital or
    exclusivity constraint. Returns are decimal fractions, not percentages.
    Stock closes only delimit the common calendar. Never replace a missing
    stock open with today's close or with a previous quote.
    """
    dates = op.index
    if (not dates.equals(close.index) or not dates.is_unique
            or not dates.is_monotonic_increasing or dates.tz is not None):
        raise ValueError("inconsistent HK sessions")
    dates = dates[dates <= END]
    if dates.empty or dates[-1] < START:
        raise ValueError("no HK warrant evaluation sessions")
    sessions = dates[max(0, dates.searchsorted(START)-4):]
    rows = signals[["model", "day", "symbol", "side"]].copy()
    rows["day"] = pd.to_datetime(rows.day)
    rows = rows[rows.day.between(START, sessions[-1])]
    if (rows.empty or rows.duplicated().any() or not rows.side.isin([-1, 1]).all()
            or not rows.day.isin(sessions).all()):
        raise ValueError("invalid HK warrant signals")
    inputs = _load(Path(root) / "hk-wheel", sessions)
    events = pd.DataFrame(_events(rows, sessions, op, *inputs))
    for key in ("raw", "stock_ret", "delay"):
        events[key] = events[key].astype(float)
    events = events.merge(pd.DataFrame({"cost": COSTS}), how="cross")
    events["net"] = (1 + events.raw) * (1 - events.cost) / (1 + events.cost) - 1
    return dict(wheel_contracts=inputs[0], wheel_events=events, wheel_summary=_summarize(events))
