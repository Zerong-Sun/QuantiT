"""Descriptive tests on one stored daily series. No portfolio or order access."""
from __future__ import annotations

import pandas as pd
from quantit.analysis.trendlines import ema, sma, polynomial_regression, savitzky_golay
from quantit.research.signal_ic import spearman_ic


def compare(frame, horizon):
    if horizon not in (1, 5, 20):
        raise ValueError("仅支持 1、5、20 日")
    close = frame.close
    signals = {
        "因果 SG 41 − 多项式 60": (savitzky_golay(close,41,2,causal=True) - polynomial_regression(close,60,2)) / close,
        "EMA 8 − EMA 30": (ema(close,8) - ema(close,30)) / close,
        "SMA 50 − SMA 200": (sma(close,50) - sma(close,200)) / close,
        "20 日动量": close.pct_change(20, fill_method=None),
        "20 日低波动": -close.pct_change(fill_method=None).rolling(20).std(),
    }
    future = frame.open.shift(-horizon-1) / frame.open.shift(-1) - 1
    def score(x, y):
        ic = spearman_ic(x,y)
        return None if pd.isna(ic) else round(ic,4)
    sample = pd.DataFrame({**signals, "future":future}).dropna().tail(750)
    split = int(len(sample) * .7)
    if split < 60 + horizon or len(sample)-split < 30:
        raise ValueError("共同有效样本不足，需更多完整日线")
    # Purge labels that would reach into the later evaluation window.
    early, late = sample.iloc[:split-horizon-1], sample.iloc[split:]
    return dict(start=str(sample.index[0].date()), end=str(sample.index[-1].date()),
                asof=str(frame.index[-1].date()), split=str(late.index[0].date()),
                early=len(early), late=len(late), source=frame.attrs.get("source"),
                basis=frame.attrs.get("basis"),
                rows=[dict(name=k, early=score(early[k],early.future), late=score(late[k],late.future))
                      for k in signals])
