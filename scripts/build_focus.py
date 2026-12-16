"""Read frozen research panels, reproduce the original strategies and stress them."""

import argparse
import json

import pandas as pd

from quantit.research.factor_lab import COST, local_panel, weights, simulate
from quantit.research.factor_mining import candidates, ranks, select
from quantit.research.focus import attribution, compare, matched, metrics, sectors
from scripts.prepare_factor_lab import ROOT

STORE = ROOT / "validation"


def membership(path, score, y):
    panel = pd.read_csv(path, index_col=0)
    panel.index = pd.PeriodIndex(panel.index, freq="M")
    panel = panel.reindex_like(y)
    if not panel.dropna().isin([0, 1]).all().all():
        raise ValueError("Invalid membership flag")
    valid = panel.notna().all(axis=1)
    if not valid.any():
        raise ValueError("No dated constituent overlap")
    interval = valid.loc[valid[valid].index[0] : valid[valid].index[-1]]
    if not interval.all():
        raise ValueError("Missing intermediate membership snapshot")
    return score.reindex_like(y).where(panel.eq(1)).loc[interval.index]


def reproduce(ident, run):
    path = "model_eval.json" if ident == "master_hk" else "mining.json"
    archived = json.loads((ROOT / "results" / path).read_text())["strategies"]
    original = next(s["series"] for s in archived if s["id"] == ident)
    for a, b in zip(original, run["series"]):
        if a["date"] != b["date"] or any(
            abs(a[k] - b[k]) > 1e-7 for k in ("net", "base", "stress", "stressBase")
        ):
            raise ValueError(f"Baseline drift: {ident} {a['date']}")
    if len(original) != len(run["series"]):
        raise ValueError("Unexpected evaluation window")


def decisions(score, flags, month, previous):
    if month not in score.index or month not in flags.index:
        raise ValueError("Missing signal or observation month")
    current = score.loc[month].where(flags.loc[month])
    old = pd.Series(previous, dtype=float).reindex(current.index, fill_value=0)
    # A name that loses signal eligibility can still be sold at a verified open.
    available = flags.loc[month].reindex(current.index, fill_value=False)
    if set(previous) - set(available[available].index):
        raise ValueError("Review unavailable prior holdings")
    target = weights(current, old, flags.loc[month])
    eligible = current.dropna().index
    return dict(
        holdings=target[target > 0].to_dict(),
        baseline={s: 1 / len(eligible) for s in eligible},
    )


def evaluate(venue, month, prior):
    r, extra, mask, y, _, flags = local_panel(ROOT, venue)
    signals = list(candidates(r, extra, mask))
    selected = select(signals, y)
    signed = [
        ranks(s.values) * selected[s.key]["direction"]
        for s in signals
        if selected[s.key]["selected"]
    ]
    multi = sum(signed) / len(signed)
    y = y.loc["2024":]
    group = sectors(y.columns)
    cost = COST[venue]
    models = [
        (
            "mine_frozen_" + venue,
            ("美股" if venue == "us" else "港股") + "多因子",
            multi,
        )
    ]
    if venue == "hk":
        from scripts.expand_focus_hk import WIDE, expanded_runs

        wide = (
            expanded_runs(selected) if (WIDE / "predictions.parquet").exists() else {}
        )
        seeds = [
            pd.read_parquet(STORE / f"hk_master_{seed}.parquet")
            for seed in [42, 7, 101]
        ]
        models.append(("master_hk", "港股 MASTER", seeds[0]))
    for ident, title, score in models:
        original, w, b, base = compare("original", "原策略", score, y, flags, cost)
        archive = compare("archive", "旧版口径复核", score, y, flags, cost)[0]
        reproduce(ident, archive)
        variants = [original]
        unbuffered, _ = simulate(score, y, flags, cost, buffer=False)
        variants.append(metrics("unbuffered", "原池无缓冲", unbuffered, base))
        neutral = matched(score, y, flags, cost, b, group)
        variants.append(metrics("sector", "行业权重匹配 · 无缓冲", neutral, base))
        path = STORE / f"{venue}_members.csv"
        if path.exists():
            inside = membership(path, score, y)
            window = y.loc[inside.index]
            label = "标普 500" if venue == "us" else "恒生指数"
            variants.append(
                compare(
                    "members", label + " 历史成分交集", inside, window, flags, cost
                )[0]
            )
            variants.append(
                compare("aligned", "同期原池", score, window, flags, cost)[0]
            )
        if venue == "hk":
            variants.extend(wide.get(ident, []))
            common = multi.reindex_like(seeds[0]).notna() & seeds[0].notna()
            left, right = ranks(multi.where(common)), ranks(seeds[0].where(common))
            for key, name, values in [
                ("factor", "共同池多因子", left),
                ("master", "共同池 MASTER", right),
                ("blend", "共同池两模型各半", left + right),
            ]:
                variants.append(compare(key, name, values, y, flags, cost)[0])
            if ident == "master_hk":
                for seed, values in zip([7, 101], seeds[1:]):
                    variants.append(
                        compare(str(seed), f"随机种子 {seed}", values, y, flags, cost)[
                            0
                        ]
                    )
                variants.append(
                    compare(
                        "seeds",
                        "三种子排名等权",
                        sum(map(ranks, seeds)),
                        y,
                        flags,
                        cost,
                    )[0]
                )
        if abs(archive["base"] - original["base"]) > 1e-8:
            variants.append(archive)
        exposure, contrib = attribution(w, b, y, group)
        book = decisions(score, flags, month, prior.get(ident, {}).get("holdings", {}))
        advice = (
            "剔除最佳三个月后仍领先，继续观察。"
            if original["trimmed"] > 0
            else "剔除最佳三个月后优势消失，先观察集中风险。"
        )
        if original["lower"] <= 0 <= original["upper"]:
            advice += "区块重采样区间包含零，超额证据有限。"
        item = dict(
            id=ident,
            name=title,
            venue=venue,
            asof=str((month - 1).end_time.date()),
            advice=advice,
            months=len(y),
            forwardMonths=0,
            variants=variants,
            sectors=exposure,
            contributors=contrib,
            holdings=[dict(symbol=k, weight=v) for k, v in book["holdings"].items()],
        )
        print(
            ident,
            [
                (a["id"], round(a["annual"] * 100, 2), round(a["base"] * 100, 2))
                for a in variants
            ],
            flush=True,
        )
        yield item, book


def build(month, commit):
    from quantit.research.focus_ledger import record, previous

    path = STORE / "focus.sqlite3"
    prior = previous(path, month)
    items, books = [], {}
    for v in ("us", "hk"):
        for entry, book in evaluate(v, month, prior):
            items.append(entry)
            books[entry["id"]] = book
    if not commit:
        return
    timestamp, earliest, counts = record(path, month, books)
    for entry in items:
        entry.update(
            recordedAt=timestamp,
            earliestTrade=earliest,
            forwardMonths=counts.get(entry["id"], 0),
        )
    notes = [
        "12 月首期采用 11 月末信号，新建独立研究目标。最早观察日不代表成交，未核实的月份不计收益。",
        "本页等权基准持有所有可交易合格股。旧回放在停牌持仓不再合格时可能少配置一只，已单独复核。",
        "行业按主营业务静态分组。行业匹配版每月在行业内部取前 20%，不设持有缓冲，停牌冻结后匹配剩余预算。归因为原策略各月主动毛收益的算术和。",
        "历史成分交集只限制可选股，训练、排名和市场输入仍来自原池。成分缺失和退市缺价尚未消除，交集等权不代表指数。",
        "扩容版用 116 只港股的面板和逐月恒指成分。多因子沿用原选型，MASTER 重新训练。0011.HK 私有化按 155 港元应收款估值，2 月冻结至 3 月再配置。",
        "历史样本已用于选型，区间仅供敏感性分析。美股止于 2026-10，港股止于 2026-11。",
    ]
    dest = ROOT / "results/focus.json"
    dest.with_suffix(".tmp").write_text(
        json.dumps(dict(items=items, notes=notes), ensure_ascii=False, allow_nan=False)
    )
    dest.with_suffix(".tmp").replace(dest)
    from scripts.update_focus import refresh
    refresh()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--month", default="2026-12")
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    build(pd.Period(args.month, freq="M"), args.record)
