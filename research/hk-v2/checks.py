"""Diagnostic comparisons after parameter lock. Never used for selection."""

import json
from dataclasses import replace
import pandas as pd
import numpy as np
from lab import OUT, ROOT, Params, Panel, run, save


def summarize(r):
    v = np.r_[1.0, np.cumprod(1 + np.asarray(r))]
    return 100 * (v[-1] - 1), 100 * min(v / np.maximum.accumulate(v) - 1)


def main():
    p = Panel()
    best = Params(**json.loads((OUT / "locked.json").read_text())["params"])
    nav, _ = run(p, best, "test")
    variants = {"V1": Params(), "无择时": replace(best, gate="off"), "V2": best}
    rows = []
    for name, cfg in variants.items():
        n, _ = run(p, cfg, "test")
        ratio = nav.gross.mean() / n.gross.mean()
        rows.append([name, ratio, *summarize(n.ret), *summarize(n.ret * ratio)])
    ctrl = pd.DataFrame(
        rows, columns=["策略", "缩放", "累计%", "回撤%", "等敞口累计%", "等敞口回撤%"]
    ).set_index("策略")
    save(ctrl, "matched")
    print(ctrl.round(3))
    rng = np.random.default_rng(17)
    for width in (10, 20, 40):
        ix = rng.integers(0, len(nav), (3000, 1 + len(nav) // width))
        ix = ((ix[:, :, None] + np.arange(width)) % len(nav)).reshape(3000, -1)[
            :, : len(nav)
        ]
        print(
            width,
            100
            * np.quantile(np.prod(1 + nav.ret.values[ix], axis=1) - 1, [0.025, 0.975]),
        )
    years = pd.DataFrame(
        {
            k: pd.read_csv(OUT / (k + "_test.csv"), index_col="date").ret
            for k in ["V1", "V2"]
        }
    )
    annual = (1 + years).groupby(years.index.str[:4]).prod() * 100 - 100
    save(annual, "years")
    print(annual)
    comp = pd.read_csv(OUT / "comparison.csv", index_col=0)
    data = {
        "periods": comp.reset_index().round(3).to_dict("records"),
        "matched": ctrl.reset_index().round(3).to_dict("records"),
        "curves": {
            k: pd.read_csv(OUT / (k + "_test.csv")).equity.round().tolist()
            for k in ["V1", "V2"]
        },
    }
    data["curves"]["HSI"] = pd.read_csv(OUT / "V2_test.csv")["index"].round().tolist()
    data["stress"] = pd.read_csv(OUT / "stress.csv").tail(5).net.round(2).tolist()
    (ROOT.parents[1] / "web/src/data/hkV2.json").write_text(
        json.dumps(data, ensure_ascii=False)
    )


if __name__ == "__main__":
    main()
