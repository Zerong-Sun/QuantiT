"""Re-evaluate archived Qlib Alpha158 with next-open monthly returns."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
import pandas as pd

BASE = Path.home() / ".quantit/closeloop"
EXPERIMENT = BASE / "experiments/alpha158-2026-10-20-v1"
DEST = Path.home() / ".quantit/research/factor_lab/results/alpha158.json"

NAMES = dict(
    KMID="实体相对开盘",
    KLEN="振幅相对开盘",
    KMID2="实体占振幅",
    KUP="上影线相对开盘",
    KUP2="上影线占振幅",
    KLOW="下影线相对开盘",
    KLOW2="下影线占振幅",
    KSFT="收盘位置偏移",
    KSFT2="收盘位置相对振幅",
    OPEN="开收比",
    HIGH="高收比",
    LOW="低收比",
    VWAP="均价收盘比",
    ROC="历史价与现价比",
    MA="均线与现价比",
    STD="价格相对波动",
    BETA="回归斜率",
    RSQR="趋势拟合度",
    RESI="趋势残差",
    MAX="区间高点比",
    MIN="区间低点比",
    QTLU="价格上分位比",
    QTLD="价格下分位比",
    RANK="价格分位",
    RSV="收盘区间位置",
    IMAX="高点位置",
    IMIN="低点位置",
    IMXD="高低点间距",
    CORR="量价相关",
    CORD="量价变化相关",
    CNTP="上涨日占比",
    CNTN="下跌日占比",
    CNTD="涨跌日占比差",
    SUMP="上涨幅度占比",
    SUMN="下跌幅度占比",
    SUMD="涨跌幅度占比差",
    VMA="均量与现量比",
    VSTD="成交量相对波动",
    WVMA="量加权波动变异系数",
    VSUMP="增量占比",
    VSUMN="缩量占比",
    VSUMD="量增减占比差",
)


def monthly(panel, features):
    # The stored row at t contains raw Qlib output from t-1 (experiment.build_features).
    calendar = panel.index
    if not calendar.is_unique or not calendar.is_monotonic_increasing or not features.index.is_unique:
        raise ValueError("Non-unique keys or unordered price calendar")
    pos = np.flatnonzero(~calendar.to_period("M").duplicated())[1:]
    entries = calendar[pos]
    signals = calendar[pos - 1].rename("date")
    quotes = (
        panel["open"].where((panel["open"] > 0) & (panel["volume"] > 0)).loc[entries].set_axis(signals)
    )
    labels = quotes.shift(-1) / quotes - 1
    selected = features.loc[features.index.get_level_values("date").isin(entries)].copy()
    selected.index = pd.MultiIndex.from_arrays(
        [
            selected.index.get_level_values("date").map(dict(zip(entries, signals))),
            selected.index.get_level_values("instrument"),
        ],
        names=["date", "instrument"],
    )
    return selected.replace([np.inf, -np.inf], np.nan), labels


def points(series):
    return [dict(date=str(d.date()), value=round(float(x), 8)) for d, x in series.dropna().items()]


def summarize(code, formula, features, labels):
    data = features[code].unstack("instrument").reindex_like(labels)
    mask = data.notna() & labels.notna()
    x, y = data.where(mask).rank(axis=1), labels.where(mask).rank(axis=1)
    scores = x.corrwith(y, axis=1).where(mask.sum(axis=1) >= 15).dropna()
    median = data.median(axis=1).where(data.count(axis=1) >= 3)
    latest = data.iloc[-1].dropna()
    view = dict(
        venue="cn",
        n=len(latest),
        asof=str(data.index[-1].date()),
        unit="原值",
        ic=round(float(scores.mean()), 8) if len(scores) >= 12 else None,
        icSeries=points(scores),
        icMonths=len(scores),
        series=points(median),
        top=[dict(symbol=s, value=round(float(v), 8)) for s, v in latest.nlargest(10).items()],
    )
    name = NAMES[code if code.startswith("K") else re.sub(r"\d+$", "", code)]
    factor = dict(
        id="alpha158_" + code.lower(),
        name=f"{name} · {code}",
        group="Alpha158",
        description="月末截面中位数，代码末尾的滚动窗口以交易日计。",
        formula=formula,
        advice="榜单按原值从高到低排列。结合分年 IC 检查方向稳定性，注意多重检验和样本偏差。",
        source="Microsoft Qlib · Alpha158",
        markets=[view],
    )
    if scores.empty:
        return factor, None
    date = scores.index[-1]
    sample = pd.DataFrame({"factor": data.loc[date], "1D": labels.loc[date]}).dropna()
    sample.index.name = "asset"
    sample["group"] = code
    sample["date"] = date
    return factor, sample.reset_index().set_index(["date", "asset"])


def build():
    from alphalens.performance import factor_information_coefficient
    from qlib.contrib.data.loader import Alpha158DL

    manifest = json.loads((EXPERIMENT / "manifest.json").read_text())
    panel_path = BASE / "qlib_cn_2026-10-20/panel.parquet"
    if (
        manifest["feature_lag_sessions"] != 1
        or hashlib.sha256(panel_path.read_bytes()).hexdigest() != manifest["panel_sha256"]
    ):
        raise ValueError("Unexpected feature lag or modified price panel")
    panel = pd.read_parquet(panel_path)
    features, labels = monthly(panel, pd.read_parquet(EXPERIMENT / "features.parquet"))
    formulas, codes = Alpha158DL.get_feature_config()
    if len(codes) != 158 or set(codes) != set(features.columns):
        raise ValueError("Feature set differs from Qlib Alpha158")
    factors, samples = [], []
    for code, formula in zip(codes, formulas):
        factor, sample = summarize(code, formula, features, labels)
        factors.append(factor)
        if sample is not None:
            samples.append(sample)
    # Alphalens expects a timedelta column label. Values here span one monthly rebalance.
    checked = factor_information_coefficient(pd.concat(samples), by_group=True)["1D"]
    for code, factor in zip(codes, factors):
        series = factor["markets"][0]["icSeries"]
        if series and not np.isclose(
            checked.loc[pd.Timestamp(series[-1]["date"]), code], series[-1]["value"], rtol=0, atol=1e-7
        ):
            raise ValueError(f"Alphalens IC mismatch for {code}")
    return dict(
        factors=factors,
        projects=[
            dict(
                id="qlib",
                name="Microsoft Qlib",
                url="https://github.com/microsoft/qlib",
                status="已运行",
                description="读取本地 Alpha158 特征，并逐项匹配 Qlib 的 158 条公式。",
                advice="先按价量类别检查冗余，再用独立时间段复验。",
                evidence=f"{labels.shape[1]} 只 A 股，{len(labels)} 个月末截面，行情截至 {panel.index[-1].date()}。",
            ),
            dict(
                id="alphalens",
                name="Alphalens Reloaded",
                url="https://github.com/stefan-jansen/alphalens-reloaded",
                status="已核验",
                description="调用 factor_information_coefficient 核对每个因子最后一个有效月的秩相关。",
                advice="只复核统计实现。IC 不含成本，也不代表收益率。",
                evidence=f"通过 {len(samples)} 项末期交叉检查，误差容限为 0.0000001。",
            ),
        ],
        notes=[
            "Alpha158 使用固定 A 股研究名单。月末信号于次日开盘进入，至下一月末信号次日开盘退出，要求两端有量且开盘价为正。",
            "IC 为各月原值与开盘区间收益的秩相关均值，月内至少 15 对，需 12 个有效月。使用完整历史样本，未校正多重检验、涨跌停、成本或选样偏差。",
        ],
    )


if __name__ == "__main__":
    result = build()
    DEST.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=DEST.parent, delete=False, encoding="utf-8") as temp:
        json.dump(result, temp, ensure_ascii=False, allow_nan=False)
    os.replace(temp.name, DEST)
    print([p["evidence"] for p in result["projects"]])
