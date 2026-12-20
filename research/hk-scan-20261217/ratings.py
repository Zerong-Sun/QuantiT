"""All candidates, next open to open five sessions later; overlapping events."""

from replay import CFG, load, ranked, ROOT
import pandas as pd

book, _ = load()
dates = list(book)
events = []
for i, d in enumerate(dates):
    if d < "2026-09-30" or i + 6 >= len(dates):
        continue
    for r in ranked(book[d], CFG).itertuples():
        a = book[dates[i + 1]].at[r.code, "open"]
        b = book[dates[i + 6]].at[r.code, "open"]
        if not (a > 0 and b > 0):
            continue
        div = sum(book[t].at[r.code, "dividend"] for t in dates[i + 2 : i + 7])
        borrow = 0.0
        if r.side < 0:
            for j in range(i + 1, i + 6):
                borrow += (
                    book[dates[j]].at[r.code, "close"]
                    * CFG["borrow"]
                    * (pd.Timestamp(dates[j + 1]) - pd.Timestamp(dates[j])).days
                    / 365
                )
        ret = (r.side * (b + div - a) - CFG["one_way"] * (a + b) - borrow) / a
        events.append((d, r.code, r.grade, r.side, 100 * ret))
x = pd.DataFrame(events, columns=["date", "code", "grade", "side", "return"])
x.to_csv(ROOT / "backtest/events.csv", index=False, encoding="utf-8-sig")
print(
    x.groupby("grade")["return"]
    .agg(["count", "mean", "median", lambda x: (x > 0).mean()])
    .round(4)
)
print(x.groupby(["grade", "side"])["return"].agg(["count", "mean"]).round(3))
