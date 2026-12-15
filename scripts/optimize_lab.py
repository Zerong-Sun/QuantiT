"""Run with PYTHONPATH=$HOME/.quantit/research/factor_lab/external/python:. .venv311/bin/python -m scripts.optimize_lab."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
import pandas as pd

from quantit.research.us_returns import adjusted

ROOT = Path.home() / ".quantit/research/factor_lab"
URL = "https://github.com/PyPortfolio/PyPortfolioOpt"
COST = .001


def shrinkage(daily):
    """Ledoit–Wolf estimate towards scaled identity, using the ML covariance."""
    x = (daily-daily.mean()).to_numpy()
    n, p = x.shape
    sample = x.T @ x / n
    target = np.eye(p)*np.trace(sample)/p
    distance = np.square(sample-target).sum()
    # E ||xx' - S||² / n, computed without materializing n outer products.
    error = (np.square(np.square(x).sum(axis=1)).mean()-np.square(sample).sum())/n
    alpha = np.clip(error/distance, 0, 1) if distance > 0 else 1.
    return pd.DataFrame(252*((1-alpha)*sample+alpha*target),
                        index=daily.columns, columns=daily.columns)


def minimum_variance(close, date):
    from pypfopt import EfficientFrontier

    daily = close.loc[close.index < date].tail(253).pct_change(fill_method=None).dropna()
    if len(daily) < 210 or not np.isfinite(daily.values).all():
        raise ValueError("Insufficient complete daily returns")
    cov = shrinkage(daily)
    model = EfficientFrontier(None, cov, weight_bounds=(.01, .10), solver="CLARABEL")
    w = pd.Series(model.min_volatility()).reindex(close.columns)
    if w.isna().any() or w.min() < .009999 or w.max() > .100001 or abs(w.sum()-1) > 1e-6:
        raise ValueError("Infeasible optimization")
    return w/w.sum()


def step(old, target, returns, exit_book=False):
    if not np.isfinite(returns.values).all() or returns.min() <= -1:
        raise ValueError("Invalid opening returns")
    turnover = float((target-old).abs().sum())
    ending = target*(1+returns)
    gross = float(ending.sum())
    def result(rate):
        return (1-rate*turnover)*gross*(1-rate*int(exit_book))-1
    return ending/gross, result(COST), result(2*COST), turnover+int(exit_book)


def replay(close, opening, start="2024-01", end="2026-10"):
    periods = opening.index.to_period("M")
    first = opening.loc[~periods.duplicated()]
    months = pd.period_range(start, pd.Period(end, freq="M")+1, freq="M")
    first = first.loc[first.index.to_period("M").isin(months)]
    if not first.index.to_period("M").equals(months) or first.isna().any().any() or (first <= 0).any().any():
        raise ValueError("Incomplete monthly opening data")
    equal = pd.Series(1/len(close.columns), index=close.columns)
    old = benchmark = equal*0
    series = []
    for i, date in enumerate(first.index[:-1]):
        target = minimum_variance(close, date)
        returns = first.iloc[i+1]/first.iloc[i]-1
        final = i == len(first)-2
        old, net, stress, traded = step(old, target, returns, final)
        benchmark, base, stress_base, base_traded = step(benchmark, equal, returns, final)
        series.append(dict(date=str(months[i]), net=net, stress=stress, base=base,
                           stressBase=stress_base, turnover=traded, baseTurnover=base_traded))
    return series


def build(root=ROOT):
    chips = json.loads((Path(__file__).resolve().parents[1]/"quantit/api/blue_chips.json").read_text())
    names = [r["symbol"] for r in chips if r["market"] == "us"]
    data = {s: adjusted(root, s, pd.read_parquet(root/f"us_{s}.parquet")) for s in names}
    close, opening = (pd.concat({s:f[k] for s,f in data.items()}, axis=1).sort_index()
                      for k in ("close","open"))
    series = replay(close, opening)
    df = pd.DataFrame(series)
    def report(key):
        r = df[key]
        nav = (1+r).cumprod()
        dd = nav/nav.cummax().clip(lower=1)-1
        return f"年化收益 {nav.iloc[-1]**(12/len(nav))-1:.2%}，年化波动 {r.std()*np.sqrt(12):.2%}，最大回撤 {dd.min():.2%}"
    evidence = f"{len(df)} 个月。最小方差{report('net')}。等权{report('base')}。"
    advice = "先比较风险与成本，再看收益。采用当前蓝筹名单回放，有幸存者偏差，未独立验证。"
    description = (f"美股 {len(names)} 只蓝筹，每月开盘前用最近 252 个交易日的完整收益估计 Ledoit–Wolf 收缩协方差，"
                   "持仓限制 1% 至 10%。同池等权按相同开盘价调仓，按漂移后权重计算双边成交额，"
                   "单边假设 10 基点，压力情景翻倍。含初始建仓与期末平仓。")
    return {"strategies":[dict(id="optimizer-us-lw",name="美股蓝筹 · 收缩最小方差",venue="us",
                               description=description,advice=advice,source=URL,series=series)],
            "projects":[dict(id="pyportfolioopt",name="PyPortfolioOpt",url=URL,status="本地已回测",
                             description=description, advice=advice,evidence=evidence)],
            "notes":[evidence]}


if __name__ == "__main__":
    payload = build()
    out = ROOT/"results/optimizer.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=out.parent, delete=False) as stream:
        json.dump(payload, stream, ensure_ascii=False, allow_nan=False)
    Path(stream.name).replace(out)
    print(payload["notes"])
