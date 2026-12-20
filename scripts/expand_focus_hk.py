"""Independent HK expansion using dated HSI rosters, never mutate the frozen seed panel."""

from concurrent.futures import ThreadPoolExecutor
import json
import pandas as pd

from quantit.data.daily_store import clean, sina
from scripts.prepare_factor_lab import ROOT

STORE = ROOT / "validation"
WIDE = STORE / "hk_expanded"


def collect():
    WIDE.mkdir(exist_ok=True)
    rows = json.loads((STORE / "hk_members_audit.json").read_text())["coverage"]
    panel = pd.read_csv(STORE / "hk_members.csv", index_col="month")
    extra = sorted({s for row in rows for s in row["absent"]})
    for s in extra:
        panel[s] = [int(s in row["absent"]) for row in rows]
    assert panel.sum(axis=1).tolist() == [row["full"] for row in rows]
    panel.to_csv(WIDE / "members.csv")

    def fetch(symbol):
        dest = WIDE / f"hk_{symbol}.parquet"
        try:
            if not dest.exists():
                if symbol in extra:
                    frame = clean(sina("hk", symbol), "hk").loc[
                        "2013-01-01":"2026-12-15"
                    ]
                else:
                    frame = pd.read_parquet(ROOT / dest.name)
                if frame.empty or not frame.index.is_unique:
                    raise ValueError("No unique history")
                frame.to_parquet(dest)
            df = pd.read_parquet(dest)
            return dict(
                venue="hk",
                symbol=symbol,
                first=str(df.index.min().date()),
                last=str(df.index.max().date()),
            )
        except Exception as exc:
            print(symbol, str(exc)[:90], flush=True)
            return dict(venue="hk", symbol=symbol, error=str(exc)[:160])

    with ThreadPoolExecutor(4) as pool:
        manifest = list(pool.map(fetch, panel.columns))
    (WIDE / "manifest.json").write_text(json.dumps(manifest, indent=2))
    print("Loaded", sum("error" not in item for item in manifest), len(manifest))


def cash_event(y, flags, january_open):
    """0011.HK becomes a fixed claim in January. Keep it frozen until March."""
    symbol = "0011.HK"
    if not 140 < january_open < 160:
        raise ValueError("Check terminal share-price scale")
    y.loc["2026-01", symbol] = 155 / january_open - 1
    y.loc["2026-02", symbol] = 0.0
    flags.loc["2026-02", symbol] = False
    # This only releases a settled claim, no stock is purchased after delisting.
    flags.loc["2026-03", symbol] = True


def expanded_runs(selected):
    from quantit.research.factor_lab import local_panel, COST
    from quantit.research.factor_mining import candidates, ranks
    from quantit.research.focus import compare

    r, extra, mask, y, _, flags = local_panel(WIDE, "hk")
    y = y.loc["2024":].copy()
    members = pd.read_csv(WIDE / "members.csv", index_col=0)
    members.index = pd.PeriodIndex(members.index, freq="M")
    members = members.reindex_like(y)
    if members.isna().any().any() or members.iloc[-1].sum() < 60:
        raise ValueError("Incomplete HSI histories")
    if members.loc["2026-02":, "0011.HK"].any():
        raise ValueError("Unexpected membership after cash event")
    cash_event(
        y,
        flags,
        pd.read_parquet(WIDE / "hk_0011.HK.parquet").loc["2026-01"].open.iloc[0],
    )
    directed = [
        ranks(s.values.reindex_like(y).where(members.eq(1)))
        * selected[s.key]["direction"]
        for s in candidates(r, extra, mask)
        if selected[s.key]["selected"]
    ]
    factor = sum(directed) / len(directed)
    master = (
        pd.read_parquet(WIDE / "predictions.parquet")
        .reindex_like(y)
        .where(members.eq(1))
    )
    common = master.notna() & factor.notna()
    result = {}
    for key, score in [("mine_frozen_hk", factor), ("master_hk", master)]:
        run, w, b, _ = compare(
            "wide", "恒指扩容 · 历史成分", score, y, flags, COST["hk"]
        )
        print(
            key,
            "expanded",
            run["annual"],
            run["base"],
            score.count(axis=1).min(),
            score.count(axis=1).max(),
            "proxy marks",
            int(
                (((w + b) > 0) & ~flags.shift(-1, fill_value=False).loc[y.index])
                .sum()
                .sum()
            ),
            flush=True,
        )
        shared = compare(
            "wide_common",
            "扩容 · 两模型共同池",
            score.where(common),
            y,
            flags,
            COST["hk"],
        )[0]
        result[key] = [run, shared]
    return result


if __name__ == "__main__":
    from scripts.run_master_lab import predict
    from quantit.research.factor_lab import local_panel

    collect()
    r, extra, mask, y, _, _ = local_panel(WIDE, "hk")
    predict(r, extra, mask, y).to_parquet(WIDE / "predictions.parquet")
