import sys, importlib.util, json
from dataclasses import replace, asdict
import numpy as np
import pandas as pd
from feed_us import BASE, CODES, ROOT, MEM

sys.path.insert(0, str(ROOT.parents[1]))
from quantit.research.us_returns import adjusted

spec = importlib.util.spec_from_file_location(
    "shared_daily", ROOT.parent / "hk-v2/lab.py"
)
lab = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = lab
spec.loader.exec_module(lab)
FIELDS = "open high low close volume".split()
START = "2026-12-17"
TRAIN = ("2017-01-01", "2022-12-31")
VALID = ("2023-01-01", "2024-12-31")
TEST = ("2025-01-01", "2026-12-16")
BASELINE = lab.Params(
    entry="early",
    learn=True,
    slots=5,
    vol=True,
    hold=10,
    gate="strict",
    exit="atr",
    cost=0.001,
)


def history():
    tail = json.loads((ROOT / "tail.json").read_text())
    frames = {}
    for t in CODES:
        f = (
            adjusted(
                BASE,
                t,
                pd.read_parquet(
                    BASE / (("sector_" if t == "SPY" else "us_") + t + ".parquet")
                ),
            )
            .loc["2016-05":"2026-12-14"]
            .copy()
        )
        if abs(f.raw_close.iloc[-1] - tail[t]["2026-12-14"][3]) > 0.06:
            raise ValueError((t, f.raw_close.iloc[-1], tail[t]["2026-12-14"]))
        scale = f.close.iloc[-1] / f.raw_close.iloc[-1]
        f[FIELDS[:4]] = f[FIELDS[:4]] / scale
        for day, row in tail[t].items():
            if day > "2026-12-14":
                f.loc[pd.Timestamp(day)] = [*row, row[3]]
        frames[t] = f
    x = pd.concat(frames, axis=1).reindex(frames["SPY"].index)
    x.tail(155).to_csv(ROOT / "seed.csv", float_format="%.12g")
    return x


def panel(x, train=False):
    idx = x["SPY"]
    o, h, l, c, v, raw = [
        x.xs(k, axis=1, level=1).drop(columns="SPY") for k in FIELDS + ["raw_close"]
    ]
    mem = (
        MEM.reindex(c.index.strftime("%Y-%m"), method="ffill")
        .set_axis(c.index)[list(c)]
        .eq(1)
    )
    # Keep HK training dates independent. Pass the US weights explicitly on all forward runs.
    if train:
        lab.PERIODS["train"] = TRAIN
    w = None if train else pd.read_csv(ROOT / "weights.csv", index_col=0)
    p = lab.Panel((o, c, h, l, v, mem, idx), w, raw)
    if train:
        p.weights.to_csv(ROOT / "weights.csv")
    p.raw = raw
    p.scale = c / raw
    r5 = c.pct_change(5, fill_method=None)
    mom = c.shift(5) / c.shift(65) - 1
    vol = c.pct_change(fill_method=None).rolling(20).std()
    ma = c.rolling(60).mean()
    loc = (c - l) / (h - l).replace(0, np.nan)
    ok = mem & (v * raw >= 1e8) & (raw >= 5) & (vol >= 0.005) & (vol <= 0.08)
    p.scores = {}
    for mode in ["pullback", "trend", "reversal", "breakout"]:
        score = pd.DataFrame(0.0, index=c.index, columns=c.columns)
        for s in [1, -1]:
            align = (s * mom > 0.04) & (s * (c - ma) > 0)
            turn = (s * (loc - 0.5) > 0.1) & (s * c.diff() > 0)
            filt = {
                "pullback": align & (s * r5 < -0.01) & turn,
                "trend": align & (s * r5 > 0) & turn,
                "reversal": (s * p.z < -1) & turn,
                "breakout": align
                & (
                    s
                    * (
                        c
                        - (
                            h.shift().rolling(10).max()
                            if s == 1
                            else l.shift().rolling(10).min()
                        )
                    )
                    > 0
                ),
            }[mode]
            strength = -s * p.z if mode == "reversal" else s * mom / vol
            score = score.mask(ok & filt, s * strength)
        p.scores[mode] = score
        p.orders[mode, True] = [
            [
                (int(j), int(np.sign(row[j])))
                for j in np.argsort(-abs(row), kind="stable")
                if row[j]
            ]
            for row in score.values
        ]
    p.orders["early", True] = [
        [(j, s) for j, s in row if ok.iat[i, j]]
        for i, row in enumerate(p.orders["early", True])
    ]
    p.scores["early"] = p.model
    return p


def evaluate(p, cfg, period, side=0):
    key = (cfg.entry, True)
    saved = p.orders[key]
    if side:
        p.orders[key] = [[(j, s) for j, s in row if s == side] for row in saved]
    try:
        nav, tr = lab.run(p, cfg, period)
    finally:
        p.orders[key] = saved
    summary = lab.stats(nav, tr)
    summary["fees"] = summary.pop("cost")
    spy = p.idx.loc[slice(*period)]
    summary.update(
        spy=100 * (spy.close.iloc[-1] / spy.open.iloc[0] - 1),
        longs=int((tr.side == 1).sum()),
        shorts=int((tr.side == -1).sum()),
    )
    summary["score"] = summary["net"] + 0.75 * summary["dd"]
    return summary, nav, tr


def research():
    p = panel(history(), True)
    cases = [
        replace(BASELINE, entry=mode, hold=h, slots=n, exit=e)
        for mode in p.scores
        for h in (3, 5, 10, 20)
        for n in (3, 5)
        for e in ("atr", "atr_only")
    ]
    rows = []
    for cfg in cases:
        st, _, _ = evaluate(p, cfg, VALID)
        rows.append({**asdict(cfg), **st})
    grid = pd.DataFrame(rows)
    grid.to_csv(ROOT / "grid.csv", index=False)
    eligible = grid[(grid.longs >= 10) & (grid.shorts >= 10)]
    best = cases[eligible.score.idxmax()]
    print(best, flush=True)
    (ROOT / "config.json").write_text(json.dumps(asdict(best), indent=2))
    results = []
    for label, period in [
        ("train", TRAIN),
        ("validation", VALID),
        ("test", TEST),
        ("2025", ("2025-01-01", "2025-12-31")),
        ("2026", ("2026-01-01", TEST[1])),
    ]:
        for name, cfg, side in [
            ("baseline", BASELINE, 0),
            ("selected", best, 0),
            ("long", best, 1),
            ("short", best, -1),
            ("stress", replace(best, cost=0.0025, borrow=0.06), 0),
        ]:
            st, nav, tr = evaluate(p, cfg, period, side)
            results.append(dict(period=label, variant=name, **st))
            if label == "test" and name == "selected":
                nav.to_csv(ROOT / "test_nav.csv")
                tr.to_csv(ROOT / "test_trades.csv", index=False)
    r = pd.DataFrame(results)
    r.to_csv(ROOT / "results.csv", index=False)
    print(
        r.query("period=='test' or variant=='selected'").round(2).to_string(index=False)
    )


if __name__ == "__main__":
    research()
