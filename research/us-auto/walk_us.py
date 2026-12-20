"""Expanding-window replay. Design is retrospective, each annual fit uses only past data."""

from risk_us import focus
from model_us import panel, history, BASELINE, ROOT, evaluate, replace, pd

if __name__ == "__main__":
    p = panel(history())
    cfgs = []
    for days in (2, 4, 6):
        focus(p, days)
        for mode in p.scores:
            if mode == "early":
                continue  # IC weights trained through 2022
            for hold in (5, 10, 20):
                cfgs.append(
                    replace(
                        BASELINE,
                        entry=mode + str(days),
                        vol=False,
                        size=0.05,
                        slots=3,
                        hold=hold,
                        exit="atr_only",
                    )
                )
    rows = []
    for year in range(2021, 2027):
        train = ("2017-01-01", f"{year-3}-12-31")
        valid = (f"{year-2}-01-01", f"{year-1}-12-31")
        period = (f"{year}-01-01", f"{year}-12-31")
        ranks = []
        for cfg in cfgs:
            a = evaluate(p, cfg, train)[0]
            b = evaluate(p, cfg, valid)[0]
            if b["longs"] >= 10 and b["shorts"] >= 5:
                ranks.append((min(a["score"] * 2 / (year - 2019), b["score"]), cfg))
        score, cfg = max(ranks, key=lambda z: z[0])
        rows.append(
            dict(
                year=year,
                mode=cfg.entry,
                hold=cfg.hold,
                past_score=score,
                **evaluate(p, cfg, period)[0],
            )
        )
    r = pd.DataFrame(rows)
    print(r.round(3).to_string(index=False))
    print("compound", (1 + r.net / 100).prod() - 1)
    r.to_csv(ROOT / "walk.csv", index=False)
