"""Restrict the broader-market ranks to the existing, current blue-chip list."""
import json
from pathlib import Path

import pandas as pd

from quantit.research.factor_lab import COST, features, local_panel, simulate, metrics
from scripts.prepare_factor_lab import ROOT


def main():
    pool = json.loads((Path(__file__).resolve().parents[1]/"quantit/api/blue_chips.json").read_text())
    records = []
    for venue in ["us","hk"]:
        names = [row["symbol"] for row in pool if row["market"] == venue]
        r,extra,mask,y,can,_ = local_panel(ROOT,venue)
        x = features(r,extra,mask)
        y = y.loc["2024":,names]
        for name,signal in [("equal", x["mom"]),("mom", x["mom"]),("residual",x["residual"]),
                            ("balanced", x["mom"]+x["residual"]+x["lowvol"])]:
            score = signal.where(x["residual"].notna() & x["mom"].notna() & x["lowvol"].notna())
            score = score.reindex_like(y)
            ret,_ = simulate(score,y,can[names],COST[venue],broad=name=="equal")
            if name=="equal":
                base = ret
            records.append(dict(venue=venue,name=name,minimum=score.count(axis=1).min(),**metrics(ret,base)))
    result = pd.DataFrame(records)
    result.to_csv(ROOT/"results/blue.csv",index=False)
    print(result[["venue","name","minimum","net","excess","stress_excess","drawdown","recent"]].round(4))


if __name__ == "__main__":
    main()
