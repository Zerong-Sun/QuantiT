"""Isolated HK daily research; no account, scheduler or order access."""

from pathlib import Path
import json
from dataclasses import dataclass, replace, asdict
import numpy as np
import pandas as pd
from scipy.signal import savgol_coeffs

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "results"
DATA = Path.home() / ".quantit"
W = DATA / "research/factor_lab/validation/hk_expanded"
PERIODS = {
    "train": ("2021-04-01", "2023-12-31"),
    "validation": ("2024-01-01", "2024-12-31"),
    "test": ("2025-01-01", "2026-09-30"),
    "recent": ("2026-10-01", "2026-12-16"),
}
BASE = json.loads((ROOT.parent / "hk-scan-20261217/rules.json").read_text())


def load():
    mem = pd.read_csv(W / "members.csv", index_col=0)
    bars = json.loads((ROOT.parent / "hk-scan-20261217/bars.json").read_text())

    def tail(t):
        return (
            pd.DataFrame(
                [r[:6] for r in bars[t]],
                columns="date open close high low volume".split(),
            )
            .set_index("date")
            .astype(float)
            .rename(index=pd.Timestamp)
            .loc[:"2026-12-16"]
        )

    idx = pd.read_parquet(DATA / "indices_cache/_HSI_1d.parquet").loc[
        "2020":"2026-12-11"
    ]
    idx = pd.concat([idx, tail("HSI").loc["2026-12-14":]])
    frames = {}
    for t in mem:
        f = pd.read_parquet(W / f"hk_{t}.parquet").loc["2020":"2026-12-15"].copy()
        if t != "0011.HK":
            end = tail("0" + t[:4])
            assert f.index[-1] >= pd.Timestamp("2026-12-14")
            if t == "1929.HK":
                f[["open", "close", "high", "low"]] *= 1 - 0.35 / f.close.iloc[-1]
            f = pd.concat([f, end.loc[end.index > f.index[-1]]])
        frames[t] = f
    dfs = [
        pd.DataFrame({k: f[col] for k, f in frames.items()}).reindex(idx.index)
        for col in ["open", "close", "high", "low", "volume"]
    ]
    members = mem.reindex(idx.index.strftime("%Y-%m")).set_axis(idx.index).eq(1)
    assert idx.index.is_unique and members.loc["2021-04":].sum(axis=1).min() >= 55
    return (*dfs, members, idx)


def sg(c, n, k=1):
    coef = savgol_coeffs(n, 2, deriv=k, pos=n - 1, use="dot")
    a = np.einsum(
        "ijk,k->ij",
        np.lib.stride_tricks.sliding_window_view(np.log(c.values), n, axis=0),
        coef,
    )
    return pd.DataFrame(
        a * 100, index=c.index[n - 1 :], columns=c.columns
    ).reindex_like(c)


def fit(factors, o, ok):
    # t+1 open -> t+6 open. Never use labels which end beyond training.
    train = o.loc[: PERIODS["train"][1]]
    y = (train.shift(-6) / train.shift(-1) - 1).where(ok.loc[train.index])
    yr = y.rank(axis=1)
    rows = []
    for key, v in factors.items():
        r = v.reindex_like(y).where(y.notna()).rank(axis=1, pct=True)
        ic = r.corrwith(yr, axis=1)
        spread = y.where(r > 0.8).mean(axis=1) - y.where(r <= 0.2).mean(axis=1)
        rows.append([key, ic.mean(), spread.mean(), ic.count()])
    f = pd.DataFrame(rows, columns=["factor", "ic", "spread", "days"]).set_index(
        "factor"
    )
    weight = f.ic / f.ic.abs().sum() + f.spread / f.spread.abs().sum()
    f["weight"] = weight / weight.abs().sum()
    return f


def regime(idx, c, mem):
    ma = c.rolling(20).mean()
    breadth = (c > ma).where(mem & ma.notna()).mean(axis=1)
    trend = idx.close / idx.close.rolling(60).mean() - 1
    return pd.Series(
        np.select(
            [(trend > 0) & (breadth >= 0.55), (trend < 0) & (breadth <= 0.45)],
            [1, -1],
            0,
        ),
        index=c.index,
    ), breadth


class Panel:
    def __init__(self, data=None, weights=None, raw_close=None):
        o, c, h, l, v, mem, idx = load() if data is None else data
        self.time = c.index
        self.codes = list(c)
        self.idx = idx
        self.member = mem
        self.op = o.values
        self.mark = c.ffill().values
        self.reg, self.breadth = regime(idx, c, mem)
        self.state = self.reg.values
        self.days = c.index.to_series().diff().dt.days.values
        ret = c.pct_change(fill_method=None)
        self.vol = ret.rolling(20).std().values
        self.atr = (
            (np.maximum(h, c.shift()) - np.minimum(l, c.shift()))
            .rolling(14)
            .mean()
            .values
        )
        s, a, slow = sg(c, 11), sg(c, 11, 2), sg(c, 21)
        self.s = s.values
        z = (c - c.rolling(60).mean()) / c.rolling(60).std()
        gap = c.shift().rolling(20).mean() / c - 1
        loc = (c - l) / (h - l).replace(0, np.nan)
        spot = c if raw_close is None else raw_close
        liq = spot * v
        ok = mem & (liq >= BASE["min_turnover"]) & z.notna() & (spot >= 1) & loc.notna()
        edge = BASE["close_location"]
        bull = ok & (s > 0) & (a > 0) & (ret > 0) & (loc >= edge)
        bear = ok & (s < 0) & (a < 0) & (ret < 0) & (loc <= 1 - edge) & (gap > 0)
        side = bull.astype(int) - bear.astype(int)
        left = (
            ok
            & (z <= -1)
            & (gap > 0)
            & (s < 0)
            & (a > 0)
            & (s > s.shift())
            & (s.shift() > s.shift(2))
        )
        right = (
            ok
            & (z >= 1)
            & (gap < 0)
            & (s > 0)
            & (a < 0)
            & (s < s.shift())
            & (s.shift() < s.shift(2))
        )
        early = left.astype(int) - right.astype(int)
        brk = ((side == 1) & (c > h.shift())) | ((side == -1) & (c < l.shift()))
        self.mode = {
            "base": side,
            "early": early,
            "break": side.where(brk, 0),
            "blend": side + early,
        }
        fac = {
            "slow_change": slow.diff(),
            "break_distance": (c - (h.shift() + l.shift()) / 2) / c,
            "z60": z,
            "daily": ret,
            "location": loc,
            "acceleration": a,
            "gap20": gap,
        }
        self.weights = fit(fac, o, ok) if weights is None else weights
        model = sum(
            (x.where(ok).rank(axis=1, pct=True) - 0.5) * self.weights.at[k, "weight"]
            for k, x in fac.items()
        )
        self.model, self.z, self.ret = model, z, ret
        self.orders = {}
        for name, b in self.mode.items():
            boost = ((b == 1) & (gap > 0.01) & (z <= -1)) | ((b == -1) & (z > -1))
            score = (
                (slow.diff() * b > 0).astype(int) + brk.astype(int) + boost.astype(int)
            )
            for learned in [False, True]:
                val = (model * b if learned else score).values
                ranks = []
                for i, row in enumerate(b.values):
                    js = np.flatnonzero(row)
                    ranks.append(
                        [
                            (int(j), int(row[j]))
                            for j in sorted(
                                js,
                                key=lambda j: (
                                    -val[i, j],
                                    -abs(ret.iat[i, j]),
                                    -liq.iat[i, j],
                                    j,
                                ),
                            )
                        ]
                    )
                self.orders[name, learned] = ranks
        self.missing = (mem & c.isna()).sum().sum()
        self.settle = self.codes.index("0011.HK") if "0011.HK" in self.codes else None


@dataclass(frozen=True)
class Params:
    entry: str = "base"
    learn: bool = False
    slots: int = 5
    size: float = 0.0
    vol: bool = False
    hold: int = 5
    exit: str = "fixed"
    gate: str = "off"
    cost: float = 0.0025
    borrow: float = 0.03


def allowable(reg, gate, side):
    if gate == "off":
        return 1.0
    if reg == 0:
        return 0.5 if gate == "soft" else 0.0
    return 1.0 if reg == side else 0.0


def run(p, cfg, period, *, positions=None):
    start, end = PERIODS[period] if isinstance(period, str) else period
    candidates = p.orders[cfg.entry, cfg.learn]
    dates = np.flatnonzero((p.time >= start) & (p.time <= end))
    eq = cash = 1e6
    pos = {}
    rows = []
    deals = []
    for i in dates:
        d = p.time[i]
        reg = p.state[i - 1]
        closed = set()
        fees = 0
        for j, (sign, entry, n, k, atr, early) in list(pos.items()):
            mark = p.mark[i - 1, j]
            fee = n * mark * cfg.borrow * p.days[i] / 365 if sign < 0 else 0
            cash -= fee
            fees += fee
            pnl = sign * (mark / entry - 1)
            stop, take = (0.04, 0.06) if cfg.exit == "fixed" else (2 * atr, 3 * atr)
            cross = sign * p.s[i - 1, j] < 0 and (
                not early or i - k >= 3 or np.any(sign * p.s[k:i, j] > 0)
            )
            reason = (
                "regime"
                if not allowable(reg, cfg.gate, sign)
                else "stop"
                if pnl <= -stop
                else "take"
                if pnl >= take
                else "trend"
                if cross and cfg.exit != "atr_only"
                else "time"
                if i - k >= cfg.hold
                else ""
            )
            price = p.op[i, j]
            if j == p.settle and d >= pd.Timestamp("2026-01-15"):
                price = 155.0
                reason = "settled"
            if reason and price > 0:
                cash += n * price * (sign - cfg.cost)
                fees += n * price * cfg.cost
                deals.append(
                    (
                        p.codes[j],
                        sign,
                        p.time[k - 1],
                        p.time[k],
                        entry,
                        d,
                        price,
                        n,
                        reason,
                    )
                )
                del pos[j]
                closed.add(j)
        used = sum(n * p.mark[i - 1, j] for j, (_, _, n, *_) in pos.items())
        for j, sign in candidates[i - 1]:
            if len(pos) >= cfg.slots:
                break
            if j in closed or j in pos:
                continue
            price = p.op[i, j]
            if not price > 0:
                continue
            limit = allowable(reg, cfg.gate, sign)
            if not limit:
                continue
            size = cfg.size or 1 / cfg.slots
            if cfg.vol:
                size = min(0.15, max(0.05, 0.10 * 0.02 / max(0.001, p.vol[i - 1, j])))
            amount = eq * size * limit
            if cfg.gate != "off" or cfg.size or cfg.vol:
                amount = min(amount, eq * limit - used)
                if amount < eq * 0.01:
                    break
            n = amount / price
            cash -= amount * (sign + cfg.cost)
            fees += amount * cfg.cost
            used += amount
            pos[j] = (
                sign,
                price,
                n,
                i,
                p.atr[i - 1, j] / p.mark[i - 1, j],
                p.s[i - 1, j] * sign < 0,
            )
        values = [sign * n * p.mark[i, j] for j, (sign, _, n, *_) in pos.items()]
        nxt = cash + sum(values)
        assert nxt > 0
        rows.append(
            (
                d,
                nxt,
                nxt / eq - 1,
                sum(map(abs, values)) / nxt,
                sum(values) / nxt,
                fees,
                len(pos),
                reg,
            )
        )
        eq = nxt
    nav = pd.DataFrame(
        rows,
        columns=["date", "equity", "ret", "gross", "net", "cost", "count", "state"],
    ).set_index("date")
    trades = pd.DataFrame(
        deals,
        columns=[
            "code",
            "side",
            "signal",
            "entry",
            "price",
            "exit",
            "fill",
            "units",
            "reason",
        ],
    )
    if positions is not None:
        positions.update(pos)
    return nav, trades


def stats(nav, trades):
    v = np.r_[1e6, nav.equity]
    return dict(
        net=100 * (v[-1] / 1e6 - 1),
        dd=100 * (v / np.maximum.accumulate(v) - 1).min(),
        gross=nav.gross.mean() * 100,
        flat=(nav["count"] == 0).mean() * 100,
        annual_vol=nav.ret.std() * np.sqrt(252) * 100,
        cost=nav.cost.sum(),
        closed=len(trades),
    )


def variants():
    b = Params()
    single = {"V1": b, "IC": replace(b, learn=True), "vol": replace(b, vol=True)}
    for field, values in dict(
        entry=["early", "break", "blend"],
        slots=[3, 8, 10],
        size=[0.05, 0.10, 0.15],
        hold=[2, 3, 10, 20],
        exit=["atr", "atr_only"],
        gate=["soft", "strict"],
    ).items():
        for v in values:
            single[f"{field}_{v}"] = replace(b, **{field: v})
    grid = {}
    for entry in ["base", "early", "break", "blend"]:
        for learn in [False, True]:
            for hold in [5, 10, 20]:
                for gate in ["soft", "strict"]:
                    key = f"{entry}-{int(learn)}-{hold}-{gate}"
                    grid[key] = Params(entry, learn, 5, 0.10, True, hold, "atr", gate)
    return single, grid


def save(df, name):
    df.to_csv(OUT / (name + ".csv"), encoding="utf-8-sig", float_format="%.8f")


def evaluate(p, variants, period):
    return pd.DataFrame({k: stats(*run(p, v, period)) for k, v in variants.items()}).T


def main():
    OUT.mkdir(exist_ok=True)
    p = Panel()
    save(p.weights, "weights")
    print("missing", p.missing, flush=True)
    single, grid = variants()
    val = evaluate(p, grid, "validation")
    val["score"] = val.net + val.dd * 0.5
    winner = val.score.idxmax()
    best = grid[winner]
    save(val.sort_values("score", ascending=False), "validation")
    (OUT / "locked.json").write_text(
        json.dumps(dict(key=winner, params=asdict(best)), indent=2)
    )
    print(winner, val.loc[winner], flush=True)
    pairs = {"V1": Params(), "V2": best}
    tables = []
    for period in ["train", "validation", "test", "recent"]:
        table = evaluate(p, pairs, period)
        for label, cfg in pairs.items():
            n, t = run(p, cfg, period)
            idx = p.idx.loc[n.index]
            n["index"] = idx.close / idx.open.iloc[0] * 1e6
            table.loc[label, "HSI"] = 100 * (n["index"].iloc[-1] / 1e6 - 1)
            save(n, label + "_" + period)
            save(t, label + "_" + period + "_trades")
        tables.append(table.assign(period=period))
    out = pd.concat(tables)
    print(out.round(2).to_string(), flush=True)
    save(out, "comparison")
    save(
        pd.concat(
            [
                evaluate(p, single, period).assign(period=period)
                for period in ["validation", "test"]
            ]
        ),
        "ablation",
    )
    stress = {
        f"{k}_{fee}_{borrow}": replace(cfg, cost=fee / 10000, borrow=borrow)
        for k, cfg in pairs.items()
        for fee, borrow in [(0, 0), (10, 0.03), (25, 0.03), (50, 0.06), (75, 0.10)]
    }
    save(evaluate(p, stress, "test"), "stress")
    control = {
        "cash": replace(best, gate="off"),
        "fixed": replace(best, exit="fixed"),
        "rule": replace(best, learn=not best.learn),
        "equal10": replace(best, vol=False),
        "gate_swap": replace(best, gate="strict" if best.gate == "soft" else "soft"),
    }
    save(evaluate(p, control, "test"), "controls")
    save(
        pd.concat(
            [
                run(p, c, "test")[0]
                .groupby("state")
                .agg({"ret": ["count", "mean"], "gross": "mean", "net": "mean"})
                .assign(version=k)
                for k, c in pairs.items()
            ]
        ),
        "regime",
    )


if __name__ == "__main__":
    main()
