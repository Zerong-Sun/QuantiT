from pathlib import Path
import pandas as pd, json

root = Path.home() / ".quantit/research/factor_lab/validation/hk_expanded"
d = json.load(open("bars.json"))
out = {}
for k in list(d)[:115]:
    c = pd.read_parquet(root / f"hk_{k[1:]}.HK.parquet").close
    out[k] = c.loc["2026-07"] / c.loc["2026-08-03"] * float(d[k][0][2])
pd.DataFrame(out).to_csv("july.csv")
