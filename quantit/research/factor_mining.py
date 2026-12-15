"""Frozen cross-sectional factor screening on the factor-lab monthly snapshots.

Period t always denotes the holding month. Ranks use only t-1 and earlier.
Selection is fit only on complete labels before the embargo month.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm

from quantit.research.factor_lab import COST, local_panel, simulate

TRAIN_START = pd.Period("2017-01", freq="M")
PURGE = pd.Period("2023-12", freq="M")
TEST = pd.Period("2024-01", freq="M")
WINDOWS = (3, 4, 6, 9, 12, 18, 24, 36)
MAX_CORR = .65
MAX_MODEL = 5


@dataclass
class Signal:
    key: str
    name: str
    family: str
    group: str
    formula: str
    values: pd.DataFrame


def candidates(ret, extra, eligible):
    """Yield raw scores. Shift exactly once after computing all trailing features."""
    market = ret.mean(axis=1)
    log = np.log1p(ret)
    beta = ret.rolling(24, min_periods=18).cov(market).div(
        market.rolling(24, min_periods=18).var(), axis=0)
    residual = ret - beta.mul(market, axis=0)
    relative = ret.sub(market, axis=0)

    def make(kind, label, group, formula, value, width=None):
        tail = f"_{width}" if width else ""
        suffix = f" · {width} 月" if width else ""
        raw = value.replace([np.inf, -np.inf], np.nan).where(eligible).shift()
        return Signal("mine_" + kind + tail, label + suffix, kind, group, formula, raw)

    for w in WINDOWS:
        roll = ret.rolling(w)
        mean, std = roll.mean(), roll.std()
        up = ret.clip(lower=0)
        down = -ret.clip(upper=0)
        total = log.rolling(w).sum()
        old = log.shift(w).rolling(w).sum()
        neg_risk = down.pow(2).rolling(w).mean().pow(.5)
        pos_risk = up.pow(2).rolling(w).mean().pow(.5)
        rel = relative.rolling(w)
        rr = residual.shift().rolling(w)
        window = f"近 {w} 个月"
        for kind, label, group, formula, values in [
            ("trend", "累计涨幅", "趋势", "复合收益", np.expm1(total)),
            ("skip", "跳月动量", "趋势", "跳过最近一个月的复合收益", np.expm1(total.shift())),
            ("accel", "趋势加速度", "趋势", "对数收益合计减此前等长区间合计", total-old),
            ("consistency", "上涨频率", "趋势", "正收益月份占比", ret.gt(0).where(ret.notna()).rolling(w).mean()),
            ("efficiency", "方向效率", "趋势", "对数收益之和 ÷ 对数收益绝对值之和", total/log.abs().rolling(w).sum()),
            ("sd", "收益波动率", "波动风险", "月收益样本标准差", std),
            ("negative", "下行波动", "波动风险", "负收益部分均方根", neg_risk),
            ("positive", "上行波动", "波动风险", "正收益部分均方根", pos_risk),
            ("best", "最大单月涨幅", "尾部风险", "最高单月收益", roll.max()),
            ("worst", "最差单月收益", "尾部风险", "最低单月收益", roll.min()),
            ("skew", "收益偏度", "尾部风险", "月收益样本偏度", roll.skew()),
            ("mean_sd", "单位风险收益", "风险调整", "月均收益 ÷ 月收益标准差", mean/std),
            ("sortino", "下行风险调整收益", "风险调整", "月均收益 ÷ 下行均方根", mean/neg_risk),
            ("market_corr", "市场相关度", "市场敏感性", "月收益与股票池月均收益的相关系数", roll.corr(market)),
            ("tracking", "跟踪误差", "市场敏感性", "个股减等权池收益的标准差", rel.std()),
            ("info", "相对信息比率", "风险调整", "超出等权池的月均收益 ÷ 跟踪误差", rel.mean()/rel.std()),
            ("resid", "残差动量", "残差", "跳过上月后，滚动贝塔残差均值 ÷ 标准差", rr.mean()/rr.std()),
            ("idiorisk", "残差风险", "残差", "跳过上月后的滚动贝塔残差标准差", rr.std()),
        ]:
            yield make(kind, label, group, window+"，"+formula, values, w)

    for key, label, group, formula in [
        ("rev5", "五日反转", "短期反转", "最近五个交易日涨幅取负"),
        ("intraday", "日内累积", "日内与隔夜", "近 63 日收盘相对开盘的对数收益之和"),
        ("overnight", "隔夜累积", "日内与隔夜", "近 63 日开盘相对前收的对数收益之和"),
        ("quiet", "低波动", "波动风险", "近 63 日收益标准差取负"),
        ("volume", "量能变化", "量价", "20 日均量 ÷ 120 日均量"),
        ("high", "距年度高点", "趋势", "月末收盘价 ÷ 近 252 日最高收盘价"),
    ]:
        yield make(key, label, group, formula, extra[key])
    yield make("session", "隔夜与日内分化", "日内与隔夜", "63 日隔夜对数收益减日内对数收益",
               extra["overnight"]-extra["intraday"])
    yield make("beta", "滚动贝塔", "市场敏感性", "近 24 月个股与等权池协方差 ÷ 等权池方差，至少 18 月", beta)


def monthly_ic(score, y):
    """Pairwise-complete Spearman ranks. No imputation of missing future returns."""
    valid = score.notna() & y.notna()
    x = score.where(valid).rank(axis=1)
    z = y.where(valid).rank(axis=1)
    return x.corrwith(z, axis=1).where(valid.sum(axis=1) >= 15)


def ranks(score):
    ranked = score.rank(axis=1, pct=True)
    return ranked.sub(ranked.mean(axis=1), axis=0)


def select(signals, y):
    """Greedy complete-link exclusion by absolute pooled rank correlation.

    Require the mean IC sign to agree across two early subperiods. Maximise the
    weaker signed mean first. Never fall back to a test-selected alternative.
    """
    dates = y.index[(y.index >= TRAIN_START) & (y.index < PURGE)]
    stats, pool = {}, []
    for s in signals:
        rank = ranks(s.values.loc[dates])
        ic = monthly_ic(rank, y.loc[dates]).dropna()
        left, right = ic.loc[:"2020"], ic.loc["2021":]
        sign = 1 if ic.mean() >= 0 else -1
        stats[s.key] = {"trainIc": number(ic.mean()), "direction": sign,
                        "trainN": len(ic), "selected": False}
        if min(len(left), len(right)) >= 24:
            weak = min(sign*left.mean(), sign*right.mean())
            if weak >= .01:
                pool.append((-weak, s.key, s.family, rank.to_numpy().ravel()))
    accepted, families = {}, set()
    for _, key, family, arr in sorted(pool):
        if family in families or len(accepted) >= MAX_MODEL:
            continue
        correlations = []
        for other in accepted.values():
            ok = np.isfinite(arr) & np.isfinite(other)
            if ok.sum() < 200:
                correlations.append(1.)
            else:
                correlations.append(abs(np.corrcoef(arr[ok], other[ok])[0, 1]))
        if any(not np.isfinite(c) or c >= MAX_CORR for c in correlations):
            continue
        stats[key].update(selected=True, maxPriorCorr=number(max(correlations, default=0)))
        accepted[key] = arr
        families.add(family)
    return stats


def number(x):
    return round(float(x), 8) if np.isfinite(x) else None


def quintiles(score, y):
    """Monthly groups from low to high. Ties stay together; sparse months excluded."""
    rank = score.rank(axis=1)
    pct = (rank-.5).div(score.count(axis=1),axis=0)
    means = pd.concat([y.where((pct >= i/5) & (pct < (i+1)/5)).mean(axis=1)
                       for i in range(5)],axis=1).dropna()
    return [number(x) for x in means.mean().to_numpy()], len(means)


def hac_p(ic):
    """Approximate two-sided mean-IC test, Bartlett kernel, three lags."""
    a = ic.dropna().to_numpy()
    if len(a) < 12:
        return 1.
    err = a-a.mean()
    var = err@err + 2*sum((1-lag/4)*(err[lag:]@err[:-lag]) for lag in range(1,4))
    return float(2*norm.sf(abs(a.sum())/np.sqrt(var))) if var > 0 else 1.


def opening_flags(root, venue, observed):
    # Do not use full-session volume to decide eligibility at the opening auction.
    if venue != "cn":
        return observed.copy()
    mask = observed.copy()
    for symbol in mask.columns:
        data = pd.read_parquet(root/f"cn_{symbol}.parquet")
        limit = .195 if symbol.startswith(("30","68")) else .095
        can = (data.open / data.close.shift() - 1).abs().lt(limit)
        can = can.groupby(can.index.to_period("M")).first()
        mask[symbol] &= can.reindex(mask.index, fill_value=False)
    return mask


def evaluate(root, venue):
    ret, extra, mask, y, _, observed = local_panel(root, venue)
    raw = list(candidates(ret, extra, mask))
    frozen = select(raw, y)
    test = y.loc[TEST:]
    dates = test.index
    factors, signed, members = [], [], []
    for s in raw:
        score = s.values.reindex_like(test)
        info = frozen[s.key]
        ic = monthly_ic(score, test).dropna()
        quantiles, qn = quintiles(score, test)
        last = score.iloc[-1].dropna()
        if info["selected"]:
            signed.append(info["direction"]*ranks(score))
            members.append(("+" if info["direction"] > 0 else "−")+s.name)
        market = dict(venue=venue, n=len(last), asof=str(dates[-1]-1), ic=number(ic.mean()),
                      series=[dict(date=str(month),value=number(value)) for month,value in ic.items()],
                      top=[dict(symbol=sym,value=number(value)) for sym,value in last.nlargest(5).items()],
                      unit="月度 Rank IC", quantiles=quantiles if qn >= 12 else [], quantileMonths=qn,
                      pHac=number(hac_p(ic)), **info)
        factors.append(dict(id=s.key,name=s.name,group=s.group,description="月末计算，下月首个开盘至再下月首个开盘检验。高低分组按原值，组合才按训练期方向翻转。",
                            formula=s.formula, source="本地因子实验 · 新浪历史日线",
                            advice="先查各市场的冻结入选标记、训练方向和留出期 IC。负向入选取低值，原值前五不等于持仓。",
                            markets=[market]))
    if not signed:
        raise ValueError(f"{venue} has no qualifying training factors")
    scores = sum(signed)/len(signed)
    flags = opening_flags(root, venue, observed)
    perf,_ = simulate(scores,test,flags,COST[venue])
    base,_ = simulate(scores,test,flags,COST[venue],broad=True)
    name = {"us":"美股","hk":"港股","cn":"A 股"}[venue]
    series = [dict(date=str(t), net=number(perf.at[t,"net"]), base=number(base.at[t,"net"]),
                   stress=number(perf.at[t,"stress"]),stressBase=number(base.at[t,"stress"]),
                   turnover=number(perf.at[t,"turnover"])) for t in dates]
    strategy = dict(id="mine_frozen_"+venue, name=name+" · 低相关因子等权组合",venue=venue,
                    description="训练期选定 "+"、".join(members)+"。按有向分位均值排序，取前 20% 等权，前 35% 保留。",
                    source="本地因子挖掘 · 2024 年起留出",
                    advice="对照同池等权与双倍成本。名单为事后可得，禁止把回放当作实时业绩。",
                    series=series)
    coverage = dict(stocks=len(test.columns),minimum=int(scores.count(axis=1).min()),
                    months=len(test), end=str(dates[-1]),selected=[k for k,v in frozen.items() if v["selected"]])
    return factors, strategy, coverage


def build(root: Path):
    factors, strategies, coverage = {}, [], {}
    for venue in ("us", "hk", "cn"):
        items, strategy, stats = evaluate(root,venue)
        for f in items:
            if f["id"] not in factors:
                factors[f["id"]] = f
            else:
                factors[f["id"]]["markets"].extend(f["markets"])
        strategies.append(strategy)
        coverage[venue] = stats
    tests = sum(len(f["markets"]) for f in factors.values())
    for f in factors.values():
        for m in f["markets"]:
            m["pAdjusted"] = min(1., m["pHac"] * tests)
    return dict(factors=list(factors.values()), strategies=strategies, coverage=coverage, notes=[
        f"共 {len(factors)} 种参数化候选，含同一经济假设的多个窗口。训练 2017-01 至 2023-11，隔离 2023-12，2024-01 起冻结检验。",
        "市场内分两段看 IC 方向，按较弱段排序，同类最多一个，合并截面排名的绝对相关须低于 0.65，每地最多五个。每月按等权排名组合。",
        "曲线为留出期月度 Rank IC，五组为原值从低到高的等权月均毛收益，完整分层不足 12 月时隐藏。前五为最后一次回测决策所用原值，不是最新建议。",
        f"留出期均值检验按三阶 HAC 正态近似，对 {tests} 次检验做 Bonferroni 校正。当前名单存在幸存者偏差，历史区间曾被其他研究使用。",
    ])
