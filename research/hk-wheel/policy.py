"""Offline one-step action values. Only completed outcomes may inform a decision."""

import pandas as pd
from feeds import ROOT


def learn(x, asof, n=20):
    past = x[(x.exit < asof) & (x.lower == 90)]
    q = past.groupby(["mode", "move", "hold"]).net.agg(["size", "mean", "sem"])
    q["score"] = q["mean"] - q["sem"]
    q["eligible"] = (q["size"] >= n) & (q.score > 0)
    return q


def select(q):
    ok = q[q.eligible]
    return int(ok.score.idxmax()[-1]) if len(ok) else 0


if __name__ == "__main__":
    x = pd.read_csv(ROOT / "trades.csv")
    x["net"] = (1 + x.raw) * 0.985 / 1.015 - 1
    q = learn(x, "2026-10-01")
    q.to_csv(ROOT / "training.csv")
    print(q)
    rows = []
    for (mode, move), g in x[(x.lower == 90) & (x.day >= "2026-10-01")].groupby(
        ["mode", "move"]
    ):
        a = select(
            q[
                (q.index.get_level_values(0) == mode)
                & (q.index.get_level_values(1) == move)
            ]
        )
        h = g[g.hold == a]
        rows.append(
            dict(
                mode=mode,
                move=move,
                action=a,
                n=len(h),
                mean=h.net.mean(),
                five_day=g[g.hold == 5].net.mean(),
            )
        )
    pd.DataFrame(rows).to_csv(ROOT / "policy.csv", index=False)
    print(rows)
