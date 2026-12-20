from model_us import *
import sqlite3


def focus(p, days):
    stable = p.reg.rolling(days).mean().abs().eq(1)
    momentum = p.idx.close.pct_change(20)
    for mode in list(p.scores):
        name = mode + str(days)
        p.orders[name, True] = [
            row if stable.iloc[i] and momentum.iloc[i] * p.state[i] > 0 else []
            for i, row in enumerate(p.orders[mode, True])
        ]
    return p


def hourly(p, cfg):
    with sqlite3.connect(
        f"file:{BASE.parents[1]}/market/hourly.sqlite3?mode=ro", uri=True
    ) as con:
        x = pd.read_sql(
            "select symbol,t,open,close from hourly where venue='us' order by t", con
        )
    x["day"] = (
        pd.to_datetime(x.t, unit="s", utc=True)
        .dt.tz_convert("America/New_York")
        .dt.tz_localize(None)
        .dt.normalize()
    )
    rows = []
    for (t, d), a in x.groupby(["symbol", "day"]):
        if t not in p.codes or d not in p.time or len(a) < 6:
            continue
        i = p.time.get_loc(d)
        if i + 6 >= len(p.time):
            continue
        j = p.codes.index(t)
        for mode in ["early", "trend", "pullback", "reversal", "breakout"]:
            for k, s in p.orders[mode, True][i]:
                if k == j and s == p.state[i]:
                    rows.append(
                        dict(
                            stock=t,
                            day=d,
                            mode=mode,
                            confirmed=s * (a.close.iloc[-1] - a.open.iloc[-2]) > 0,
                            ret=s * (p.op[i + 6, j] / p.op[i + 1, j] - 1) - 0.002,
                        )
                    )
    z = pd.DataFrame(rows)
    z.to_csv(ROOT / "hourly.csv", index=False)
    print(z.groupby(["mode", "confirmed"]).ret.agg(["size", "mean"]))


if __name__ == "__main__":
    p = panel(history())
    hourly(p, BASELINE)
    cases = []
    for days in (2, 4, 6):
        focus(p, days)
        for mode in p.scores:
            for h in [5, 10, 20]:
                cfg = replace(
                    BASELINE,
                    entry=mode + str(days),
                    vol=False,
                    size=0.05,
                    slots=3,
                    hold=h,
                    exit="atr_only",
                )
                a = evaluate(p, cfg, TRAIN)[0]
                b = evaluate(p, cfg, VALID)[0]
                cases.append(
                    dict(
                        **asdict(cfg),
                        train=a["net"],
                        valid=b["net"],
                        score=min(a["score"] / 3, b["score"]),
                        longs=b["longs"],
                        shorts=b["shorts"],
                    )
                )
    g = pd.DataFrame(cases)
    g.to_csv(ROOT / "risk_grid.csv", index=False)
    best = g[(g.shorts >= 5) & (g.longs >= 10)].nlargest(1, "score").iloc[0]
    print(best)
    cfg = lab.Params(**{k: best.to_dict()[k] for k in asdict(BASELINE)})
    (ROOT / "paper.json").write_text(json.dumps(asdict(cfg), indent=2))
    rows = []
    for period, dates in [
        ("train", TRAIN),
        ("validation", VALID),
        ("test", TEST),
        ("2025", ("2025-01-01", "2025-12-31")),
        ("2026", ("2026-01-01", TEST[1])),
    ]:
        for key, side in [("combined", 0), ("long", 1), ("short", -1), ("stress", 0)]:
            rule = replace(cfg, cost=0.0025, borrow=0.06) if key == "stress" else cfg
            stats, n, t = evaluate(p, rule, dates, side)
            rows.append(dict(period=period, variant=key, **stats))
            if period == "test" and key == "combined":
                n.to_csv(ROOT / "paper_nav.csv")
                t.to_csv(ROOT / "paper_trades.csv", index=False)
    r = pd.DataFrame(rows)
    print(
        r.query("period=='test' or variant=='combined'").round(3).to_string(index=False)
    )
    r.to_csv(ROOT / "risk.csv", index=False)
