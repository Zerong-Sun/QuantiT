"""Matched MASTER ablations on the expanded Hong Kong panel."""
import json
from tempfile import TemporaryDirectory
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from quantit.research.factor_lab import COST, local_panel, simulate
from quantit.research.factor_mining import candidates, ranks
from quantit.research.focus import metrics
from scripts.expand_focus_hk import WIDE, STORE, cash_event
from scripts.run_master_lab import ROOT, predict

CONFIGS = {
    "main": ("2017-01", 1, 42),
    "medium": ("2019-01", 1, 42),
    "short": ("2021-01", 1, 42),
    "lag2": ("2017-01", 2, 42),
    "lag3": ("2017-01", 3, 42),
    "constant": ("2017-01", 0, 42),
    "seed7": ("2017-01", 1, 7),
    "seed101": ("2017-01", 1, 101),
}


def train(folder):
    r, extra, mask, y, _, _ = local_panel(WIDE, "hk")

    def fit(key):
        start, lag, seed = CONFIGS[key]
        score = predict(r, extra, mask, y, seed, start=start, lag=lag)
        score.loc["2024":].to_parquet(folder / (key + ".parquet"))
        print("trained", key, flush=True)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(fit, CONFIGS))


def frozen_factor(r, extra, mask, members):
    data = json.loads((ROOT / "results/mining.json").read_text())
    frozen = {
        f["id"]: m["direction"]
        for f in data["factors"]
        for m in f["markets"]
        if m["venue"] == "hk" and m["selected"]
    }
    scores = [
        ranks(s.values.reindex_like(members).where(members)) * frozen[s.key]
        for s in candidates(r, extra, mask)
        if s.key in frozen
    ]
    if not scores or len(scores) != len(frozen):
        raise ValueError("Frozen factor definitions missing")
    return sum(scores) / len(scores)


def align(scores, members, flags):
    common = members & flags.loc[members.index]
    for frame in scores.values():
        common &= frame.reindex_like(members).notna()
    if common.sum(axis=1).min() < 15:
        raise ValueError("Insufficient matched coverage")
    return {key: frame.reindex_like(common).where(common) for key, frame in scores.items()}, common


def regime(r):
    """Only returns known before the opening decision."""
    trailing = (1 + r.mean(axis=1)).rolling(3).apply(lambda z: z.prod(), raw=True).shift()
    return trailing.gt(1).where(trailing.notna())


def evaluate(folder):
    r, extra, mask, y, _, flags = local_panel(WIDE, "hk")
    y = y.loc["2024":].copy()
    members = pd.read_csv(WIDE / "members.csv", index_col=0)
    members.index = pd.PeriodIndex(members.index, freq="M")
    full = members.loc[y.index].sum(axis=1)
    members = members.reindex_like(y)
    if not members.isin([0, 1]).all().all() or members.loc["2026-02":, "0011.HK"].any():
        raise ValueError("Invalid dated constituent data")
    cash_event(y, flags, pd.read_parquet(WIDE / "hk_0011.HK.parquet").loc["2026-01"].open.iloc[0])
    members = members.eq(1)
    scores = {key: pd.read_parquet(folder / (key + ".parquet")) for key in CONFIGS}
    scores["archive"] = pd.read_parquet(WIDE / "predictions.parquet")
    scores["factor"] = frozen_factor(r, extra, mask, members)
    scores, common = align(scores, members, flags)

    def blend(*keys):
        return sum(ranks(scores[k]) for k in keys) / len(keys)

    scores["windows"] = blend("main", "medium", "short")
    scores["seeds"] = blend("main", "seed7", "seed101")
    scores["lags"] = blend("main", "lag2", "lag3")
    scores["mix"] = blend("main", "factor")
    scores["ensemble"] = blend("windows", "factor")
    rising = regime(r).loc[y.index]
    if rising.isna().any():
        raise ValueError("Missing lagged market state")
    scores["state"] = scores["windows"].where(rising.astype(bool),scores["factor"],axis=0)
    names = {
        "state": "前三月上涨用三窗口，否则多因子",
        "main": "2017 起 · 市场滞后 1 月",
        "medium": "2019 起 · 市场滞后 1 月",
        "short": "2021 起 · 市场滞后 1 月",
        "lag2": "2017 起 · 市场滞后 2 月",
        "lag3": "2017 起 · 市场滞后 3 月",
        "constant": "2017 起 · 常量门控",
        "seed7": "2017 起 · 种子 7",
        "seed101": "2017 起 · 种子 101",
        "archive": "原版上涨比例口径",
        "factor": "冻结多因子",
        "windows": "三训练窗口等权",
        "seeds": "三种子等权",
        "lags": "三种市场滞后等权",
        "mix": "2017 起与多因子各半",
        "ensemble": "三窗口与多因子各半",
    }
    base, _ = simulate(scores["main"], y, flags, COST["hk"], broad=True, all_tradable=True)
    variants = []
    active = {}
    for key, score in scores.items():
        if not score.notna().equals(common):
            raise ValueError("Mismatched investable set")
        perf, _ = simulate(score, y, flags, COST["hk"])
        run = metrics("next_master_" + key, "扩容同池 · " + names[key], perf, base)
        variants.append(run)
        active[key] = perf.net-base.net
        print(key, *(round(100 * run[k], 2) for k in ("annual","base","stress","trimmed","lower","upper")), flush=True)
    count = common.sum(axis=1)
    notes = [
        f"港股 MASTER 扩容回放 {y.index[0]} 至 {y.index[-1]}，共 {len(y)} 个月。历史恒指每月 {full.min()}–{full.max()} 只，全部方案有信号且可交易的交集每月 {count.min()}–{count.max()} 只，共覆盖 {common.any().sum()} 只。基准为同池等权，单边成本 {COST['hk']:.2%}。",
        "训练固定截至 2023-11，隔离 12 月，默认种子 42、市场滞后 1 月，其他股票特征仍按原时点。上涨比例只统计有收益记录的股票，原版分母包括缺值。常量门控输入为零，组合按截面排名等权。",
        "训练和市场状态使用扩容股票全集，回放按当月历史成分限制买入。退市缺价、幸存偏差和历史池选择影响仍在，0011.HK 按现金事件处理。重复比较使用同一历史样本，不能视为独立前瞻证据。",
    ]
    for direction,label in [(True,"上涨"),(False,"非上涨")]:
        subset = rising.eq(direction)
        detail = "、".join(f"{names[key]} {active[key][subset].mean():+.2%}" for key in ("factor","windows","ensemble"))
        notes.append(f"决策前 3 个月扩容池等权累计{label}，共 {subset.sum()} 期。月均净超额为{detail}。")
    print(notes[0])
    dest = STORE / "next_master.json"
    dest.with_suffix(".tmp").write_text(json.dumps(dict(variants=variants, notes=notes), ensure_ascii=False, allow_nan=False))
    dest.with_suffix(".tmp").replace(dest)


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        train(Path(tmp))
        evaluate(Path(tmp))
