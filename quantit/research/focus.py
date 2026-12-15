"""Matched long-only comparisons and additive gross-return attribution."""

import numpy as np
import pandas as pd

from quantit.research.factor_lab import simulate

# Static business groups for research only. These are not historical GICS codes.
GROUPS = {
    "半导体": "AMAT AMD ARM ASML AVGO INTC KLAC LRCX MU NVDA QCOM TSM TXN 0981 1347 9660",
    "软件与算力": "ADBE CRM CRWD IBM MSFT NOW ORCL PANW PLTR SNOW ZM 0020 0100 2513",
    "硬件与设备": "AAPL CSCO DELL SMCI 0285 0992 1810 2382",
    "通信与内容": "BIDU CMCSA DIS GOOGL META NFLX ROKU T VZ 0700 0728 0762 0788 0941 1024 1698 9626 9888 9999",
    "消费与平台": "AMZN BABA HD JD LOW MCD NKE PDD SBUX SHOP TGT 0300 3690 6690 9618 9988",
    "日常消费": "CL COST KO MDLZ PEP PG WMT 9633",
    "汽车": "F GM LCID LI NIO RIVN TSLA XPEV 1211 2015 9863 9866 9868",
    "金融": "AXP BAC C COIN GS HOOD JPM MA MARA MS MSTR PYPL SOFI SQ V WFC 0005 0388 0939 1288 1299 1398 2318 2388 2601 2628 3328 3968 3988",
    "医药健康": "ABBV AMGN BMY CVS GILD JNJ LLY MRK MRNA PFE TMO UNH 0241 6618",
    "工业与综合": "BA CAT DE GE HON LMT RTX 0001 0669",
    "能源与原材料": "COP CVX OXY SLB SQM XOM",
    "公用与基建": "0002 0003 0006 0836 1038 1816",
    "出行与旅游": "ABNB CCL DAL RCL UAL UBER 0066 0780 9961",
}


def sectors(columns):
    lookup = {s: group for group, names in GROUPS.items() for s in names.split()}
    return pd.Series({s: lookup[s.split(".")[0]] for s in columns})


def sector_match(score, benchmark, group):
    """Match benchmark sector budgets, selecting the highest scoring fifth within each."""
    w = benchmark * 0.0
    for _, symbols in group.groupby(group).groups.items():
        budget = benchmark.loc[symbols].sum()
        if budget:
            ranked = (
                score.loc[symbols]
                .where(benchmark.loc[symbols] > 0)
                .dropna()
                .nlargest(int(np.ceil((benchmark.loc[symbols] > 0).sum() / 5)))
            )
            if ranked.empty:
                raise ValueError("No tradable names for a positive industry budget")
            w.loc[ranked.index] = budget / len(ranked)
    return w


def matched(score, y, flags, cost, base_w, group):
    old = pd.Series(0.0, index=y.columns)
    rows = []
    for t in y.index:
        # Freeze untradable incumbents. Match residual industry budgets where possible.
        available = flags.loc[t]
        frozen = old.where(~available, 0.0)
        budget = base_w.loc[t].groupby(group).sum() - frozen.groupby(group).sum()
        live = base_w.loc[t].where(available, 0.0)
        totals = live.groupby(group).sum()
        residual = budget.clip(lower=0).where(totals > 0, 0.0)
        if residual.sum() == 0 and frozen.sum() < 1 - 1e-9:
            raise ValueError("No eligible sector")
        if residual.sum():
            residual *= (1 - frozen.sum()) / residual.sum()
        live = live * group.map(residual.div(totals.where(totals > 0)).fillna(0))
        w = sector_match(score.loc[t], live, group) + frozen
        if y.loc[t][w > 0].isna().any():
            raise ValueError("Unpriced industry holding")
        gross = w @ y.loc[t].fillna(0)
        old_next = w * (1 + y.loc[t].fillna(0)) / (1 + gross)
        turnover = (w - old).abs().sum() + (old_next.sum() if t == y.index[-1] else 0.0)
        rows.append(
            [
                gross,
                turnover,
                (1 + gross) * (1 - cost * turnover) - 1,
                (1 + gross) * (1 - 2 * cost * turnover) - 1,
            ]
        )
        old = old_next
    return pd.DataFrame(
        rows, index=y.index, columns=["gross", "turnover", "net", "stress"]
    )


def annual(x):
    return float((1 + x).prod() ** (12 / len(x)) - 1)


def metrics(key, name, perf, base):
    active = perf.net - base.net
    nav = (1 + perf.net).cumprod()
    # Drop the best three active months from both legs, retaining original portfolio decisions.
    trimmed = active.index.difference(active.nlargest(3).index)
    rng = np.random.default_rng(42)
    starts = rng.integers(len(active), size=(3000, int(np.ceil(len(active) / 6))))
    indexes = (starts[:, :, None] + np.arange(6)).reshape(3000, -1)[
        :, : len(active)
    ] % len(active)
    lo, hi = np.quantile(active.to_numpy()[indexes].mean(axis=1) * 12, [0.025, 0.975])
    return dict(
        id=key,
        name=name,
        annual=annual(perf.net),
        base=annual(base.net),
        stress=annual(perf.stress),
        stressBase=annual(base.stress),
        drawdown=(nav / nav.cummax().clip(lower=1) - 1).min(),
        vol=perf.net.std() * np.sqrt(12),
        tracking=active.std() * np.sqrt(12),
        turnover=perf.turnover.mean(),
        trimmed=annual(perf.net.loc[trimmed]) - annual(base.net.loc[trimmed]),
        lower=lo,
        upper=hi,
        series=[
            dict(
                date=str(t),
                net=row.net,
                base=base.at[t, "net"],
                stress=row.stress,
                stressBase=base.at[t, "stress"],
                turnover=row.turnover,
            )
            for t, row in perf.iterrows()
        ],
    )


def compare(key, name, scores, y, flags, cost):
    score = scores.loc[y.index]
    perf, w = simulate(score, y, flags, cost)
    base, b = simulate(score, y, flags, cost, broad=True, all_tradable=key != "archive")
    return metrics(key, name, perf, base), w, b, base


def attribution(w, b, y, group):
    contribution = ((w - b) * y).sum()
    data = pd.DataFrame(
        dict(weight=w.iloc[-1], base=b.iloc[-1], contribution=contribution)
    )
    sector = data.groupby(group).sum().sort_values("weight", ascending=False)
    stocks = contribution.sort_values(ascending=False)
    return (
        sector.rename_axis("name").reset_index().to_dict("records"),
        [dict(symbol=k, contribution=v) for k, v in stocks.items()],
    )
