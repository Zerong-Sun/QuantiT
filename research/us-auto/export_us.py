import pandas as pd, json
from feed_us import ROOT

r = pd.read_csv(ROOT / "risk.csv")
r.period = r.period.astype(str)
a = pd.read_csv(ROOT / "results.csv")
n = pd.read_csv(ROOT / "paper_nav.csv")
d = dict(
    walk=pd.read_csv(ROOT/"walk.csv").round(5).to_dict("records"),
    rows=r.round(5).to_dict("records"),
    first=a.query("period=='test' and variant in ['baseline','selected']")
    .round(5)
    .to_dict("records"),
    nav=n.equity.round(2).tolist(),
)
(ROOT.parents[1] / "web/src/data/usStudy.json").write_text(
    json.dumps(d, allow_nan=False)
)
