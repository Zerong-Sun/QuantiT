"""Trendline catalog and causal/non-causal indicator computations for the desk chart."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

try:
    from scipy.signal import savgol_filter as _savgol_filter
except Exception:  # pragma: no cover - scipy may be absent in some envs
    _savgol_filter = None


def _finite(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce")


def sma(close: pd.Series, window: int) -> pd.Series:
    return _finite(close).rolling(int(window), min_periods=int(window)).mean()


def ema(close: pd.Series, window: int) -> pd.Series:
    return _finite(close).ewm(span=int(window), adjust=False).mean()


def wma(close: pd.Series, window: int) -> pd.Series:
    w = int(window)
    weights = np.arange(1, w + 1, dtype=float)

    def _calc(x: np.ndarray) -> float:
        return float(np.dot(x, weights) / weights.sum())

    return _finite(close).rolling(w, min_periods=w).apply(_calc, raw=True)


def bbi(close: pd.Series, windows: Sequence[int] = (3, 6, 12, 24)) -> pd.Series:
    parts = [sma(close, w) for w in windows]
    return sum(parts) / float(len(parts))


def dema(close: pd.Series, window: int) -> pd.Series:
    e = ema(close, window)
    return 2 * e - ema(e, window)


def tema(close: pd.Series, window: int) -> pd.Series:
    e1 = ema(close, window)
    e2 = ema(e1, window)
    e3 = ema(e2, window)
    return 3 * e1 - 3 * e2 + e3


def hma(close: pd.Series, window: int) -> pd.Series:
    w = max(2, int(window))
    half = max(1, w // 2)
    sqrt_w = max(1, int(np.sqrt(w)))
    raw = 2 * wma(close, half) - wma(close, w)
    return wma(raw, sqrt_w)


def kama(close: pd.Series, window: int = 10, fast: int = 2, slow: int = 30) -> pd.Series:
    c = _finite(close)
    n = int(window)
    change = (c - c.shift(n)).abs()
    volatility = c.diff().abs().rolling(n, min_periods=n).sum()
    er = change / volatility.replace(0, np.nan)
    fast_sc = 2 / (fast + 1)
    slow_sc = 2 / (slow + 1)
    sc = (er * (fast_sc - slow_sc) + slow_sc) ** 2
    out = pd.Series(index=c.index, dtype=float)
    prev = np.nan
    for i, (px, coef) in enumerate(zip(c.to_numpy(), sc.to_numpy())):
        if np.isnan(px):
            out.iloc[i] = np.nan
            continue
        if np.isnan(prev) or np.isnan(coef):
            prev = px
            out.iloc[i] = px
            continue
        prev = prev + coef * (px - prev)
        out.iloc[i] = prev
    return out


def alma(close: pd.Series, window: int = 9, offset: float = 0.85, sigma: float = 6.0) -> pd.Series:
    w = int(window)
    m = offset * (w - 1)
    s = sigma or 1.0
    idx = np.arange(w, dtype=float)
    weights = np.exp(-((idx - m) ** 2) / (2 * s * s))
    weights = weights / weights.sum()

    def _calc(x: np.ndarray) -> float:
        return float(np.dot(x, weights))

    return _finite(close).rolling(w, min_periods=w).apply(_calc, raw=True)


def ehlers_ssf(close: pd.Series, window: int = 15, poles: int = 2) -> pd.Series:
    """Ehlers Super Smoother Filter (2 or 3 pole). Causal recursive filter."""
    c = _finite(close).to_numpy(dtype=float)
    n = len(c)
    out = np.full(n, np.nan)
    poles = 3 if int(poles) >= 3 else 2
    a1 = np.exp(-1.414 * np.pi / max(window, 1)) if poles == 2 else np.exp(-np.pi / max(window, 1))
    if poles == 2:
        b1 = 2 * a1 * np.cos(1.414 * np.pi / max(window, 1))
        c2 = b1
        c3 = -a1 * a1
        c1 = 1 - c2 - c3
        for i in range(n):
            if np.isnan(c[i]):
                continue
            if i < 2 or np.isnan(out[i - 1]) or np.isnan(out[i - 2]):
                out[i] = c[i]
                continue
            out[i] = c1 * (c[i] + c[i - 1]) / 2 + c2 * out[i - 1] + c3 * out[i - 2]
    else:
        b1 = 2 * a1 * np.cos(1.738 * np.pi / max(window, 1))
        c1 = a1 * a1
        coef2 = b1 + c1
        coef3 = -(c1 + b1 * c1)
        coef4 = c1 * c1
        coef1 = 1 - coef2 - coef3 - coef4
        for i in range(n):
            if np.isnan(c[i]):
                continue
            if i < 3 or any(np.isnan(out[i - k]) for k in (1, 2, 3)):
                out[i] = c[i]
                continue
            out[i] = (
                coef1 * (c[i] + c[i - 1]) / 2
                + coef2 * out[i - 1]
                + coef3 * out[i - 2]
                + coef4 * out[i - 3]
            )
    return pd.Series(out, index=close.index)


def zlma(close: pd.Series, window: int = 20) -> pd.Series:
    lag = (int(window) - 1) // 2
    data = _finite(close)
    return ema(data + (data - data.shift(lag)), window)


def linear_regression(close: pd.Series, window: int = 20) -> pd.Series:
    w = int(window)
    x = np.arange(w, dtype=float)
    x_mean = x.mean()
    var = ((x - x_mean) ** 2).sum()

    def _calc(y: np.ndarray) -> float:
        y_mean = y.mean()
        slope = ((x - x_mean) * (y - y_mean)).sum() / var
        intercept = y_mean - slope * x_mean
        return float(intercept + slope * (w - 1))

    return _finite(close).rolling(w, min_periods=w).apply(_calc, raw=True)


def polynomial_regression(close: pd.Series, window: int = 40, degree: int = 2) -> pd.Series:
    w = int(window)
    deg = max(1, min(int(degree), w - 1))
    # The endpoint fit is a fixed linear combination of the trailing values.
    # A centered design keeps the Vandermonde system well conditioned.
    if w < 2:
        raise ValueError("Polynomial window must be at least two")
    design = np.vander(np.linspace(-1., 1., w), deg + 1)
    weights = design[-1] @ np.linalg.pinv(design)
    values = _finite(close).to_numpy(dtype=float)
    result = np.full(len(values), np.nan)
    if len(values) >= w:
        result[w-1:] = np.correlate(values, weights, mode="valid")
    return pd.Series(result, index=close.index, name=close.name)


def savitzky_golay(close: pd.Series, window: int = 21, degree: int = 3, causal: bool = True) -> pd.Series:
    c = _finite(close)
    w = int(window)
    if w % 2 == 0:
        w += 1
    deg = max(1, min(int(degree), w - 1))
    if not causal:
        if _savgol_filter is None:
            return polynomial_regression(c, w, deg)
        vals = c.to_numpy(dtype=float)
        mask = np.isfinite(vals)
        out = np.full_like(vals, np.nan)
        if mask.sum() >= w:
            filled = pd.Series(vals).interpolate(limit_direction="both").to_numpy()
            out = _savgol_filter(filled, window_length=w, polyorder=deg, mode="interp")
            out[~mask] = np.nan
        return pd.Series(out, index=c.index)
    # Causal: fit only on trailing window ending at t.
    return polynomial_regression(c, w, deg)


def kalman_trend(close: pd.Series, process_noise: float = 1e-5, measurement_noise: float = 1e-3) -> pd.Series:
    c = _finite(close).to_numpy(dtype=float)
    n = len(c)
    out = np.full(n, np.nan)
    q = max(float(process_noise), 1e-12)
    r = max(float(measurement_noise), 1e-12)
    x = np.nan
    p = 1.0
    for i, z in enumerate(c):
        if np.isnan(z):
            continue
        if np.isnan(x):
            x = z
            p = 1.0
            out[i] = x
            continue
        p = p + q
        k = p / (p + r)
        x = x + k * (z - x)
        p = (1 - k) * p
        out[i] = x
    return pd.Series(out, index=close.index)


def hp_filter(close: pd.Series, lamb: float = 1600.0, causal: bool = True, window: int = 60) -> pd.Series:
    c = _finite(close)
    if not causal:
        vals = c.dropna()
        if len(vals) < 4:
            return pd.Series(np.nan, index=c.index)
        trend = _hp_two_sided(vals.to_numpy(dtype=float), float(lamb))
        out = pd.Series(np.nan, index=c.index)
        out.loc[vals.index] = trend
        return out
    w = max(8, int(window))
    out = pd.Series(np.nan, index=c.index)
    arr = c.to_numpy(dtype=float)
    for i in range(len(arr)):
        start = max(0, i - w + 1)
        chunk = arr[start : i + 1]
        if np.isfinite(chunk).sum() < 4:
            continue
        finite_idx = np.where(np.isfinite(chunk))[0]
        y = chunk[finite_idx]
        trend = _hp_two_sided(y, float(lamb))
        out.iloc[i] = trend[-1]
    return out


def _hp_two_sided(y: np.ndarray, lamb: float) -> np.ndarray:
    n = len(y)
    if n < 4:
        return y.copy()
    # Solve (I + λ D'D) x = y where D is second-difference operator.
    a = np.zeros((n, n))
    for i in range(n):
        a[i, i] += 1.0
    for i in range(n - 2):
        # second difference row contributes to D'D
        # row of D: [1, -2, 1] at positions i,i+1,i+2
        idx = [i, i + 1, i + 2]
        coef = [1.0, -2.0, 1.0]
        for r, cr in zip(idx, coef):
            for c, cc in zip(idx, coef):
                a[r, c] += lamb * cr * cc
    return np.linalg.solve(a, y)


def macd(
    close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
) -> Dict[str, pd.Series]:
    dif = ema(close, fast) - ema(close, slow)
    dea = dif.ewm(span=int(signal), adjust=False).mean()
    return {"dif": dif, "dea": dea, "hist": dif - dea}


def stochastic(
    high: pd.Series, low: pd.Series, close: pd.Series, window: int = 14, smooth_k: int = 3, smooth_d: int = 3
) -> Dict[str, pd.Series]:
    lowest = _finite(low).rolling(window, min_periods=window).min()
    highest = _finite(high).rolling(window, min_periods=window).max()
    raw_k = 100 * (_finite(close) - lowest) / (highest - lowest).replace(0, np.nan)
    k = raw_k.rolling(smooth_k, min_periods=smooth_k).mean()
    d = k.rolling(smooth_d, min_periods=smooth_d).mean()
    return {"k": k, "d": d}


def kdj(
    high: pd.Series, low: pd.Series, close: pd.Series, window: int = 9, smooth_k: int = 3, smooth_d: int = 3
) -> Dict[str, pd.Series]:
    lowest = _finite(low).rolling(window, min_periods=window).min()
    highest = _finite(high).rolling(window, min_periods=window).max()
    rsv = 100 * (_finite(close) - lowest) / (highest - lowest).replace(0, np.nan)
    k = rsv.ewm(alpha=1 / smooth_k, adjust=False).mean()
    d = k.ewm(alpha=1 / smooth_d, adjust=False).mean()
    j = 3 * k - 2 * d
    return {"k": k, "d": d, "j": j}


def dmi_adx(
    high: pd.Series, low: pd.Series, close: pd.Series, window: int = 14
) -> Dict[str, pd.Series]:
    up = _finite(high).diff()
    down = -_finite(low).diff()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=high.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=high.index)
    prev_close = _finite(close).shift(1)
    tr = pd.concat(
        [
            (_finite(high) - _finite(low)).abs(),
            (_finite(high) - prev_close).abs(),
            (_finite(low) - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    atr = tr.ewm(alpha=1 / window, adjust=False).mean()
    plus_di = 100 * plus_dm.ewm(alpha=1 / window, adjust=False).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.ewm(alpha=1 / window, adjust=False).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    adx = dx.ewm(alpha=1 / window, adjust=False).mean()
    return {"plus_di": plus_di, "minus_di": minus_di, "adx": adx}


def bollinger(close: pd.Series, window: int = 20, num_std: float = 2.0) -> Dict[str, pd.Series]:
    mid = sma(close, window)
    std = _finite(close).rolling(window, min_periods=window).std()
    return {
        "mid": mid,
        "upper": mid + num_std * std,
        "lower": mid - num_std * std,
    }


def ichimoku(
    high: pd.Series,
    low: pd.Series,
    conversion: int = 9,
    base: int = 26,
    span_b: int = 52,
    displacement: int = 26,
    shift_cloud: bool = False,
) -> Dict[str, pd.Series]:
    conv = (
        _finite(high).rolling(conversion, min_periods=conversion).max()
        + _finite(low).rolling(conversion, min_periods=conversion).min()
    ) / 2
    base_line = (
        _finite(high).rolling(base, min_periods=base).max()
        + _finite(low).rolling(base, min_periods=base).min()
    ) / 2
    span_a = ((conv + base_line) / 2)
    span_b_line = (
        _finite(high).rolling(span_b, min_periods=span_b).max()
        + _finite(low).rolling(span_b, min_periods=span_b).min()
    ) / 2
    lagging = _finite(high.index.to_series()).copy()  # placeholder unused
    close_proxy = (_finite(high) + _finite(low)) / 2
    # Chikou is close shifted backward; for charting we keep unshifted causal close and label it.
    chikou = close_proxy
    if shift_cloud:
        span_a = span_a.shift(displacement)
        span_b_line = span_b_line.shift(displacement)
        chikou = close_proxy.shift(-displacement)
    return {
        "conversion": conv,
        "base": base_line,
        "span_a": span_a,
        "span_b": span_b_line,
        "chikou": chikou,
    }


def true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    prev_close = _finite(close).shift(1)
    return pd.concat(
        [
            (_finite(high) - _finite(low)).abs(),
            (_finite(high) - prev_close).abs(),
            (_finite(low) - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)


def atr(high: pd.Series, low: pd.Series, close: pd.Series, window: int = 14) -> pd.Series:
    return true_range(high, low, close).ewm(alpha=1 / window, adjust=False).mean()


def supertrend(
    high: pd.Series, low: pd.Series, close: pd.Series, window: int = 7, multiplier: float = 3.0
) -> Dict[str, pd.Series]:
    hl2 = (_finite(high) + _finite(low)) / 2
    atr_v = atr(high, low, close, window)
    upper = hl2 + multiplier * atr_v
    lower = hl2 - multiplier * atr_v
    st = pd.Series(index=close.index, dtype=float)
    direction = pd.Series(index=close.index, dtype=float)
    prev_st = np.nan
    prev_dir = 1.0
    prev_upper = np.nan
    prev_lower = np.nan
    c = _finite(close).to_numpy()
    up = upper.to_numpy()
    lo = lower.to_numpy()
    for i in range(len(c)):
        if np.isnan(c[i]) or np.isnan(up[i]) or np.isnan(lo[i]):
            st.iloc[i] = np.nan
            direction.iloc[i] = np.nan
            continue
        cur_upper = up[i]
        cur_lower = lo[i]
        if not np.isnan(prev_upper):
            cur_upper = up[i] if up[i] < prev_upper or c[i - 1] > prev_upper else prev_upper
        if not np.isnan(prev_lower):
            cur_lower = lo[i] if lo[i] > prev_lower or c[i - 1] < prev_lower else prev_lower
        if np.isnan(prev_st):
            dir_ = 1.0
            val = cur_lower
        elif prev_dir == 1:
            if c[i] < cur_lower:
                dir_ = -1.0
                val = cur_upper
            else:
                dir_ = 1.0
                val = cur_lower
        else:
            if c[i] > cur_upper:
                dir_ = 1.0
                val = cur_lower
            else:
                dir_ = -1.0
                val = cur_upper
        st.iloc[i] = val
        direction.iloc[i] = dir_
        prev_st = val
        prev_dir = dir_
        prev_upper = cur_upper
        prev_lower = cur_lower
    return {"supertrend": st, "direction": direction}


def parabolic_sar(
    high: pd.Series, low: pd.Series, close: pd.Series, step: float = 0.02, max_af: float = 0.2
) -> pd.Series:
    h = _finite(high).to_numpy()
    l = _finite(low).to_numpy()
    n = len(h)
    out = np.full(n, np.nan)
    if n < 2:
        return pd.Series(out, index=close.index)
    bull = True
    af = step
    ep = h[0]
    sar = l[0]
    for i in range(1, n):
        if np.isnan(h[i]) or np.isnan(l[i]):
            continue
        prev_sar = sar
        sar = prev_sar + af * (ep - prev_sar)
        if bull:
            sar = min(sar, l[i - 1], l[i - 2] if i >= 2 else l[i - 1])
            if l[i] < sar:
                bull = False
                sar = ep
                ep = l[i]
                af = step
            else:
                if h[i] > ep:
                    ep = h[i]
                    af = min(af + step, max_af)
        else:
            sar = max(sar, h[i - 1], h[i - 2] if i >= 2 else h[i - 1])
            if h[i] > sar:
                bull = True
                sar = ep
                ep = h[i]
                af = step
            else:
                if l[i] < ep:
                    ep = l[i]
                    af = min(af + step, max_af)
        out[i] = sar
    return pd.Series(out, index=close.index)


def donchian(high: pd.Series, low: pd.Series, window: int = 20) -> Dict[str, pd.Series]:
    upper = _finite(high).rolling(window, min_periods=window).max()
    lower = _finite(low).rolling(window, min_periods=window).min()
    return {"upper": upper, "lower": lower, "mid": (upper + lower) / 2}


COLORS = [
    "#1f6f54",
    "#2f5f9e",
    "#b06a1a",
    "#8a3f78",
    "#b23a32",
    "#1f7f8c",
    "#5d7a28",
    "#c46b2c",
    "#3d4f73",
    "#8d5a3c",
    "#3f51c6",
    "#d08900",
    "#0b7a55",
    "#8e2f9e",
    "#b4235a",
    "#2a4494",
    "#5f8f12",
    "#c45112",
    "#0c6b78",
    "#5a3aa8",
    "#2a7a36",
    "#d25a12",
    "#6d4c41",
    "#00695c",
    "#ad1457",
    "#4527a0",
    "#1565c0",
    "#ef6c00",
    "#558b2f",
    "#6a1b9a",
    "#00838f",
    "#c62828",
    "#283593",
    "#9e7b00",
    "#4e342e",
    "#00796b",
    "#7b1fa2",
    "#0277bd",
    "#e65100",
    "#33691e",
    "#880e4f",
    "#1a237e",
    "#bf360c",
    "#004d40",
    "#4a148c",
    "#01579b",
    "#827717",
    "#3e2723",
]


def _param(spec: Dict[str, Any], key: str, default: Any) -> Any:
    if key not in spec or spec[key] is None or spec[key] == "":
        return default
    return spec[key]


def _series_points(times: Sequence[str], series: pd.Series) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for t, v in zip(times, series.to_numpy()):
        if v is None or (isinstance(v, float) and (np.isnan(v) or np.isinf(v))):
            continue
        out.append({"time": t, "value": float(v)})
    return out


def _crosses(times: Sequence[str], a: pd.Series, b: pd.Series, label: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    aa = a.to_numpy(dtype=float)
    bb = b.to_numpy(dtype=float)
    for i in range(1, len(times)):
        if any(np.isnan(x) for x in (aa[i - 1], aa[i], bb[i - 1], bb[i])):
            continue
        prev = aa[i - 1] - bb[i - 1]
        cur = aa[i] - bb[i]
        if prev <= 0 < cur:
            out.append({"time": times[i], "kind": "bullish", "label": f"{label} 金叉", "direction": "up"})
        elif prev >= 0 > cur:
            out.append({"time": times[i], "kind": "bearish", "label": f"{label} 死叉", "direction": "down"})
    return out


CATALOG: List[Dict[str, Any]] = [
    {
        "id": "sma",
        "family": 1,
        "name": "简单均线 SMA",
        "pane": "main",
        "default_on": False,
        "params": [
            {"key": "fast", "label": "短窗口", "type": "int", "default": 8, "min": 2, "max": 250},
            {"key": "slow", "label": "长窗口", "type": "int", "default": 20, "min": 2, "max": 250},
        ],
        "explanation": "把过去 N 日收盘价做算术平均。窗口越大越平滑、越滞后；短线上穿长线常被看作转强，下穿看作转弱。滞后明显，震荡市容易反复交叉。",
    },
    {
        "id": "ema",
        "family": 2,
        "name": "指数均线 EMA",
        "pane": "main",
        "default_on": True,
        "params": [
            {"key": "fast", "label": "短窗口", "type": "int", "default": 8, "min": 2, "max": 250},
            {"key": "slow", "label": "长窗口", "type": "int", "default": 20, "min": 2, "max": 250},
        ],
        "explanation": "对近期价格给更高权重。比 SMA 更跟手。默认建议 8/20：短线上穿长线偏多，下穿偏空。窗口越小越敏感，也越容易假信号。",
    },
    {
        "id": "wma",
        "family": 3,
        "name": "加权均线 WMA",
        "pane": "main",
        "default_on": False,
        "params": [
            {"key": "fast", "label": "短窗口", "type": "int", "default": 10, "min": 2, "max": 250},
            {"key": "slow", "label": "长窗口", "type": "int", "default": 20, "min": 2, "max": 250},
        ],
        "explanation": "线性提高近期权重，响应介于 SMA 与 EMA 之间。交叉含义与双均线相同，同样会在横盘中频繁交叉。",
    },
    {
        "id": "bbi",
        "family": 4,
        "name": "多空线 BBI",
        "pane": "main",
        "default_on": False,
        "params": [
            {"key": "w1", "label": "窗口1", "type": "int", "default": 3, "min": 2, "max": 60},
            {"key": "w2", "label": "窗口2", "type": "int", "default": 6, "min": 2, "max": 60},
            {"key": "w3", "label": "窗口3", "type": "int", "default": 12, "min": 2, "max": 120},
            {"key": "w4", "label": "窗口4", "type": "int", "default": 24, "min": 2, "max": 120},
        ],
        "explanation": "3/6/12/24 日均线的平均，用来看多空分界。价格在 BBI 上方偏多，下方偏空。本质仍是均线，无法预判拐点。",
    },
    {
        "id": "dema_tema",
        "family": 5,
        "name": "DEMA / TEMA",
        "pane": "main",
        "default_on": False,
        "params": [
            {"key": "window", "label": "窗口", "type": "int", "default": 20, "min": 2, "max": 250},
            {"key": "kind", "label": "类型(1=DEMA,2=TEMA)", "type": "int", "default": 2, "min": 1, "max": 2},
        ],
        "explanation": "对 EMA 再平滑以降低滞后。TEMA 通常比 DEMA 更贴价格。适合想保留均线逻辑又嫌普通均线太慢时；仍会在震荡市抖动。",
    },
    {
        "id": "hma",
        "family": 6,
        "name": "赫尔均线 HMA",
        "pane": "main",
        "default_on": False,
        "params": [
            {"key": "fast", "label": "短窗口", "type": "int", "default": 10, "min": 2, "max": 120},
            {"key": "slow", "label": "长窗口", "type": "int", "default": 16, "min": 2, "max": 120},
        ],
        "explanation": "用 WMA 组合降低滞后，转向比普通均线更快。交叉可观察趋势切换，但对噪声也更敏感。",
    },
    {
        "id": "kama",
        "family": 7,
        "name": "考夫曼自适应均线 KAMA",
        "pane": "main",
        "default_on": True,
        "params": [
            {"key": "fast", "label": "短窗口", "type": "int", "default": 8, "min": 2, "max": 120},
            {"key": "slow", "label": "长窗口", "type": "int", "default": 20, "min": 2, "max": 120},
        ],
        "explanation": "按效率系数自动调节平滑：趋势强时跟得快，震荡时更钝。默认 8/20。交叉次数通常少于 EMA，但拐点确认更晚。",
    },
    {
        "id": "alma",
        "family": 8,
        "name": "阿诺德均线 ALMA",
        "pane": "main",
        "default_on": False,
        "params": [
            {"key": "window", "label": "窗口", "type": "int", "default": 9, "min": 3, "max": 120},
            {"key": "offset", "label": "偏移 offset", "type": "float", "default": 0.85, "min": 0.0, "max": 1.0, "step": 0.05},
            {"key": "sigma", "label": "平滑 sigma", "type": "float", "default": 6.0, "min": 1.0, "max": 20.0, "step": 0.5},
        ],
        "explanation": "用高斯权重平滑。offset 越大越贴近近期、滞后越小；sigma 越大越平滑。价格上穿/下穿 ALMA 可观察方向，参数需自己权衡灵敏度。",
    },
    {
        "id": "ssf",
        "family": 9,
        "name": "Ehlers 超级平滑 SSF",
        "pane": "main",
        "default_on": False,
        "params": [
            {"key": "window", "label": "窗口", "type": "int", "default": 15, "min": 5, "max": 100},
            {"key": "poles", "label": "阶数(2或3)", "type": "int", "default": 2, "min": 2, "max": 3},
        ],
        "explanation": "Ehlers 递归低通滤波，用于压噪声看趋势。窗口或阶数增大更平滑也更滞后。本身不是交叉系统，常和价格比较方向。",
    },
    {
        "id": "zlma",
        "family": 10,
        "name": "零滞后均线 ZLMA",
        "pane": "main",
        "default_on": False,
        "params": [{"key": "window", "label": "窗口", "type": "int", "default": 20, "min": 2, "max": 120}],
        "explanation": "用价格减去滞后估计再做 EMA，试图抵消均线延迟。更贴价格，但也更容易被毛刺带动。",
    },
    {
        "id": "linreg",
        "family": 11,
        "name": "滚动线性回归",
        "pane": "main",
        "default_on": False,
        "params": [{"key": "window", "label": "窗口", "type": "int", "default": 20, "min": 5, "max": 200}],
        "explanation": "在滚动窗口内做直线拟合，取窗口末端拟合值。窗口越大越稳。价格与回归线交叉可观察偏离回归，不是预测未来。",
    },
    {
        "id": "polyreg",
        "family": 12,
        "name": "滚动多项式回归",
        "pane": "main",
        "default_on": True,
        "params": [
            {"key": "window", "label": "窗口", "type": "int", "default": 40, "min": 8, "max": 200},
            {"key": "degree", "label": "阶数/拟合强度", "type": "int", "default": 2, "min": 1, "max": 5},
        ],
        "explanation": "只用过去窗口做多项式拟合（因果）。窗口是平滑长度，阶数是拟合强度：阶数越高越贴曲线、也越易过拟合。用于展示弯曲趋势，不是已验证交易信号。",
    },
    {
        "id": "savgol",
        "family": 13,
        "name": "Savitzky-Golay 平滑",
        "pane": "main",
        "default_on": False,
        "params": [
            {"key": "window", "label": "窗口(奇数)", "type": "int", "default": 21, "min": 5, "max": 101},
            {"key": "degree", "label": "阶数", "type": "int", "default": 3, "min": 1, "max": 5},
            {"key": "causal", "label": "仅用过去数据(1是/0否)", "type": "int", "default": 1, "min": 0, "max": 1},
        ],
        "explanation": "局部多项式平滑。默认因果版只看过去。若关闭因果（causal=0），会用到未来数据，只适合事后看图，不能用来判断当下买卖。",
        "uses_future_when": "causal=0",
    },
    {
        "id": "kalman",
        "family": 14,
        "name": "卡尔曼滤波趋势",
        "pane": "main",
        "default_on": False,
        "params": [
            {"key": "process_noise", "label": "过程噪声 q", "type": "float", "default": 0.00001, "min": 1e-8, "max": 0.1, "step": 1e-5},
            {"key": "measurement_noise", "label": "观测噪声 r", "type": "float", "default": 0.001, "min": 1e-6, "max": 1.0, "step": 1e-4},
        ],
        "explanation": "把价格当成带噪声观测，估计隐藏趋势。q/r 比值越大越跟手，越小越平滑。可与价格比较方向；噪声比需按品种试。",
    },
    {
        "id": "hp",
        "family": 15,
        "name": "HP 滤波趋势",
        "pane": "main",
        "default_on": False,
        "params": [
            {"key": "lamb", "label": "λ 平滑强度", "type": "float", "default": 1600, "min": 10, "max": 100000},
            {"key": "window", "label": "因果窗口", "type": "int", "default": 60, "min": 10, "max": 250},
            {"key": "causal", "label": "仅用过去数据(1是/0否)", "type": "int", "default": 1, "min": 0, "max": 1},
        ],
        "explanation": "把序列拆成趋势与周期。λ 越大趋势越平滑。默认用滚动窗口的因果近似；若 causal=0 做双侧 HP，会用到未来数据，只适合复盘。",
        "uses_future_when": "causal=0",
    },
    {
        "id": "macd",
        "family": 16,
        "name": "MACD",
        "pane": "sub",
        "default_on": False,
        "params": [
            {"key": "fast", "label": "快线", "type": "int", "default": 12, "min": 2, "max": 50},
            {"key": "slow", "label": "慢线", "type": "int", "default": 26, "min": 5, "max": 100},
            {"key": "signal", "label": "信号线", "type": "int", "default": 9, "min": 2, "max": 50},
        ],
        "explanation": "快慢 EMA 之差（DIF）及其信号线（DEA）。DIF 上穿 DEA 偏多，下穿偏空。参数越大越慢。震荡市交叉多，趋势市更有参考。",
    },
    {
        "id": "kdj",
        "family": 17,
        "name": "KDJ",
        "pane": "sub",
        "default_on": False,
        "params": [
            {"key": "window", "label": "RSV窗口", "type": "int", "default": 9, "min": 3, "max": 60},
            {"key": "smooth_k", "label": "K平滑", "type": "int", "default": 3, "min": 1, "max": 20},
            {"key": "smooth_d", "label": "D平滑", "type": "int", "default": 3, "min": 1, "max": 20},
        ],
        "explanation": "由随机指标演化，K/D 交叉看短线强弱，J 更敏感。窗口越小越灵敏。高位死叉、低位金叉是常见读法，假信号不少。",
    },
    {
        "id": "stoch",
        "family": 18,
        "name": "随机指标 Stochastic",
        "pane": "sub",
        "default_on": False,
        "params": [
            {"key": "window", "label": "窗口", "type": "int", "default": 14, "min": 3, "max": 60},
            {"key": "smooth_k", "label": "K平滑", "type": "int", "default": 3, "min": 1, "max": 20},
            {"key": "smooth_d", "label": "D平滑", "type": "int", "default": 3, "min": 1, "max": 20},
        ],
        "explanation": "看收盘价在近期高低区间中的位置。%K 上穿 %D 偏多。适合辅助超买超卖，趋势强时会长期钝化。",
    },
    {
        "id": "dmi",
        "family": 19,
        "name": "DMI / ADX",
        "pane": "sub",
        "default_on": False,
        "params": [{"key": "window", "label": "窗口", "type": "int", "default": 14, "min": 5, "max": 60}],
        "explanation": "+DI/−DI 交叉看多空主导，ADX 看趋势强弱（不指示方向）。ADX 升高表示趋势在加强。横盘时 DI 交叉参考价值下降。",
    },
    {
        "id": "bbands",
        "family": 20,
        "name": "布林带",
        "pane": "main",
        "default_on": False,
        "params": [
            {"key": "window", "label": "窗口", "type": "int", "default": 20, "min": 5, "max": 120},
            {"key": "num_std", "label": "标准差倍数", "type": "float", "default": 2.0, "min": 0.5, "max": 4.0, "step": 0.1},
        ],
        "explanation": "中轨是均线，上下轨是均值±N倍波动。带宽放大常伴随波动升温；触及轨道不自动等于反转。倍数越大轨道越宽。",
    },
    {
        "id": "ichimoku",
        "family": 21,
        "name": "一目均衡表",
        "pane": "main",
        "default_on": False,
        "params": [
            {"key": "conversion", "label": "转换线", "type": "int", "default": 9, "min": 3, "max": 30},
            {"key": "base", "label": "基准线", "type": "int", "default": 26, "min": 5, "max": 60},
            {"key": "span_b", "label": "跨度B", "type": "int", "default": 52, "min": 10, "max": 120},
            {"key": "shift_cloud", "label": "云层前移(会用未来位移,0建议)", "type": "int", "default": 0, "min": 0, "max": 1},
        ],
        "explanation": "转换线与基准线交叉类似双均线；云层看支撑压力。默认不做云层前移，避免把位移误解成当下可得信号。若开启前移，属于传统画法，含未来位移展示。",
        "uses_future_when": "shift_cloud=1",
    },
    {
        "id": "supertrend_sar_donchian",
        "family": 22,
        "name": "SuperTrend / SAR / 唐奇安",
        "pane": "main",
        "default_on": True,
        "params": [
            {"key": "st_window", "label": "ST窗口", "type": "int", "default": 7, "min": 3, "max": 50},
            {"key": "st_mult", "label": "ST倍数", "type": "float", "default": 3.0, "min": 1.0, "max": 6.0, "step": 0.1},
            {"key": "show_sar", "label": "显示SAR(1/0)", "type": "int", "default": 0, "min": 0, "max": 1},
            {"key": "donchian", "label": "唐奇安窗口(0=不显示)", "type": "int", "default": 0, "min": 0, "max": 100},
        ],
        "explanation": "SuperTrend 按 ATR 通道翻转，默认 7×3：价格翻到线上方偏多、下方偏空。SAR 点在价格上下切换；唐奇安用近期高低轨。都是跟踪止损式工具，震荡市容易来回打脸。",
    },
]


OBSERVATION_PRESETS: List[Dict[str, Any]] = [
    {
        "id": "ema_8_30",
        "name": "EMA 8/30",
        "note": "观察组合。检验段相对更好，但确认段跑输买入持有。只用于看图，不接入下单。",
        "selection": [{"id": "ema", "params": {"fast": 8, "slow": 30}}],
    },
    {
        "id": "sma_50_200",
        "name": "SMA 50/200",
        "note": "观察组合。交易较少，检验段覆盖较广，但确认段跑输买入持有。只用于看图，不接入下单。",
        "selection": [{"id": "sma", "params": {"fast": 50, "slow": 200}}],
    },
    {
        "id": "polyreg_40_2_savgol_21_3",
        "name": "多项式 40/阶2 + 因果 SG 21/阶3",
        "note": "只使用截至当日的收盘价，仅供观察。",
        "selection": [
            {"id": "polyreg", "params": {"window": 40, "degree": 2}},
            {"id": "savgol", "params": {"window": 21, "degree": 3, "causal": 1}},
        ],
    },
    {
        "id": "polyreg_60_2_savgol_41_2",
        "name": "多项式 60/阶2 + SG 41/阶2",
        "note": "观察组合。多项式回归 60/阶2 配因果 Savitzky-Golay 41/阶2。只用于看图，不接入下单。",
        "selection": [
            {"id": "polyreg", "params": {"window": 60, "degree": 2}},
            {"id": "savgol", "params": {"window": 41, "degree": 2, "causal": 1}},
        ],
    },
]


def catalog_payload() -> Dict[str, Any]:
    return {
        "indicators": CATALOG,
        "default_selection": ["ema", "kama", "polyreg", "supertrend_sar_donchian"],
        "observation_presets": OBSERVATION_PRESETS,
        "note": "这些线用于观察趋势与交叉，不代表已验证可盈利或可晋级。交叉买卖在此前抽样中没有稳定跑赢买入持有。",
        "colors": COLORS,
    }


def compute_selection(
    df: pd.DataFrame,
    selection: Sequence[Dict[str, Any]],
    interval: str = "1d",
) -> Dict[str, Any]:
    if df is None or df.empty:
        return {"series": [], "crosses": [], "warnings": ["无K线数据"]}
    need = {"open", "high", "low", "close"}
    missing = need - set(c.lower() for c in df.columns)
    # normalize columns
    cols = {c.lower(): c for c in df.columns}
    close = df[cols.get("close", "close")]
    high = df[cols.get("high", "high")] if "high" in cols else close
    low = df[cols.get("low", "low")] if "low" in cols else close

    times: List[str] = []
    for idx in df.index:
        ts = pd.Timestamp(idx)
        times.append(ts.strftime("%Y-%m-%d") if interval == "1d" else ts.isoformat())

    series_out: List[Dict[str, Any]] = []
    crosses_out: List[Dict[str, Any]] = []
    warnings: List[str] = []
    color_i = 0

    def next_color() -> str:
        nonlocal color_i
        color = COLORS[color_i % len(COLORS)]
        color_i += 1
        return color

    for item in selection:
        ind_id = str(item.get("id", ""))
        params = dict(item.get("params") or {})
        meta = next((c for c in CATALOG if c["id"] == ind_id), None)
        if meta is None:
            warnings.append(f"未知指标: {ind_id}")
            continue
        pane = meta["pane"]
        try:
            if ind_id in {"sma", "ema", "wma", "hma", "kama"}:
                fast = int(_param(params, "fast", 8 if ind_id != "wma" else 10))
                slow = int(_param(params, "slow", 20 if ind_id != "hma" else 16))
                fn = {"sma": sma, "ema": ema, "wma": wma, "hma": hma, "kama": kama}[ind_id]
                s_fast = fn(close, fast)
                if params.get("single") == 1:
                    series_out.append({"id": f"{ind_id}_{fast}", "indicator_id": ind_id,
                                       "label": f"{meta['name']} {fast}", "pane": pane,
                                       "color": next_color(), "points": _series_points(times, s_fast)})
                    continue
                s_slow = fn(close, slow)
                c1, c2 = next_color(), next_color()
                series_out.append({"id": f"{ind_id}_{fast}", "indicator_id": ind_id, "label": f"{meta['name']} {fast}", "pane": pane, "color": c1, "points": _series_points(times, s_fast)})
                series_out.append({"id": f"{ind_id}_{slow}", "indicator_id": ind_id, "label": f"{meta['name']} {slow}", "pane": pane, "color": c2, "points": _series_points(times, s_slow)})
                crosses_out.extend(_crosses(times, s_fast, s_slow, f"{ind_id.upper()} {fast}/{slow}"))
            elif ind_id == "bbi":
                windows = [int(_param(params, k, d)) for k, d in [("w1", 3), ("w2", 6), ("w3", 12), ("w4", 24)]]
                s = bbi(close, windows)
                series_out.append({"id": "bbi", "indicator_id": ind_id, "label": "BBI", "pane": pane, "color": next_color(), "points": _series_points(times, s)})
                crosses_out.extend(_crosses(times, close, s, "价格/BBI"))
            elif ind_id == "dema_tema":
                window = int(_param(params, "window", 20))
                kind = int(_param(params, "kind", 2))
                s = tema(close, window) if kind >= 2 else dema(close, window)
                label = f"{'TEMA' if kind >= 2 else 'DEMA'} {window}"
                series_out.append({"id": f"dema_tema_{window}", "indicator_id": ind_id, "label": label, "pane": pane, "color": next_color(), "points": _series_points(times, s)})
                crosses_out.extend(_crosses(times, close, s, label))
            elif ind_id == "alma":
                window = int(_param(params, "window", 9))
                offset = float(_param(params, "offset", 0.85))
                sigma = float(_param(params, "sigma", 6.0))
                s = alma(close, window, offset, sigma)
                series_out.append({"id": f"alma_{window}", "indicator_id": ind_id, "label": f"ALMA {window}", "pane": pane, "color": next_color(), "points": _series_points(times, s)})
                crosses_out.extend(_crosses(times, close, s, "价格/ALMA"))
            elif ind_id == "ssf":
                window = int(_param(params, "window", 15))
                poles = int(_param(params, "poles", 2))
                s = ehlers_ssf(close, window, poles)
                series_out.append({"id": f"ssf_{window}_{poles}", "indicator_id": ind_id, "label": f"SSF {window}/{poles}极", "pane": pane, "color": next_color(), "points": _series_points(times, s)})
            elif ind_id == "zlma":
                window = int(_param(params, "window", 20))
                s = zlma(close, window)
                series_out.append({"id": f"zlma_{window}", "indicator_id": ind_id, "label": f"ZLMA {window}", "pane": pane, "color": next_color(), "points": _series_points(times, s)})
            elif ind_id == "linreg":
                window = int(_param(params, "window", 20))
                s = linear_regression(close, window)
                series_out.append({"id": f"linreg_{window}", "indicator_id": ind_id, "label": f"线性回归 {window}", "pane": pane, "color": next_color(), "points": _series_points(times, s)})
                crosses_out.extend(_crosses(times, close, s, "价格/线性回归"))
            elif ind_id == "polyreg":
                window = int(_param(params, "window", 40))
                degree = int(_param(params, "degree", 2))
                s = polynomial_regression(close, window, degree)
                series_out.append({"id": f"polyreg_{window}_{degree}", "indicator_id": ind_id, "label": f"多项式回归 {window}/阶{degree}", "pane": pane, "color": next_color(), "points": _series_points(times, s)})
            elif ind_id == "savgol":
                window = int(_param(params, "window", 21))
                degree = int(_param(params, "degree", 3))
                causal = int(_param(params, "causal", 1)) == 1
                if not causal:
                    warnings.append("Savitzky-Golay 当前为非因果（用到未来数据），仅供复盘。")
                s = savitzky_golay(close, window, degree, causal=causal)
                series_out.append({"id": f"savgol_{window}_{degree}_{int(causal)}", "indicator_id": ind_id, "label": f"SG{'因果' if causal else '非因果'} {window}/阶{degree}", "pane": pane, "color": next_color(), "points": _series_points(times, s), "uses_future": not causal})
            elif ind_id == "kalman":
                q = float(_param(params, "process_noise", 1e-5))
                r = float(_param(params, "measurement_noise", 1e-3))
                s = kalman_trend(close, q, r)
                series_out.append({"id": f"kalman_{q}_{r}", "indicator_id": ind_id, "label": "卡尔曼趋势", "pane": pane, "color": next_color(), "points": _series_points(times, s)})
            elif ind_id == "hp":
                lamb = float(_param(params, "lamb", 1600))
                window = int(_param(params, "window", 60))
                causal = int(_param(params, "causal", 1)) == 1
                if not causal:
                    warnings.append("HP 滤波当前为双侧非因果（用到未来数据），仅供复盘。")
                s = hp_filter(close, lamb=lamb, causal=causal, window=window)
                series_out.append({"id": f"hp_{lamb}_{window}_{int(causal)}", "indicator_id": ind_id, "label": f"HP λ={lamb}{'因果' if causal else '非因果'}", "pane": pane, "color": next_color(), "points": _series_points(times, s), "uses_future": not causal})
            elif ind_id == "macd":
                fast = int(_param(params, "fast", 12))
                slow = int(_param(params, "slow", 26))
                signal = int(_param(params, "signal", 9))
                m = macd(close, fast, slow, signal)
                c1, c2, c3 = next_color(), next_color(), next_color()
                series_out.append({"id": "macd_dif", "indicator_id": ind_id, "label": "MACD DIF", "pane": pane, "color": c1, "points": _series_points(times, m["dif"])})
                series_out.append({"id": "macd_dea", "indicator_id": ind_id, "label": "MACD DEA", "pane": pane, "color": c2, "points": _series_points(times, m["dea"])})
                series_out.append({"id": "macd_hist", "indicator_id": ind_id, "label": "MACD 柱", "pane": pane, "color": c3, "style": "histogram", "points": _series_points(times, m["hist"])})
                crosses_out.extend(_crosses(times, m["dif"], m["dea"], "MACD"))
            elif ind_id == "kdj":
                window = int(_param(params, "window", 9))
                sk = int(_param(params, "smooth_k", 3))
                sd = int(_param(params, "smooth_d", 3))
                vals = kdj(high, low, close, window, sk, sd)
                c1, c2, c3 = next_color(), next_color(), next_color()
                series_out.append({"id": "kdj_k", "indicator_id": ind_id, "label": "K", "pane": pane, "color": c1, "points": _series_points(times, vals["k"])})
                series_out.append({"id": "kdj_d", "indicator_id": ind_id, "label": "D", "pane": pane, "color": c2, "points": _series_points(times, vals["d"])})
                series_out.append({"id": "kdj_j", "indicator_id": ind_id, "label": "J", "pane": pane, "color": c3, "points": _series_points(times, vals["j"])})
                crosses_out.extend(_crosses(times, vals["k"], vals["d"], "KDJ"))
            elif ind_id == "stoch":
                window = int(_param(params, "window", 14))
                sk = int(_param(params, "smooth_k", 3))
                sd = int(_param(params, "smooth_d", 3))
                vals = stochastic(high, low, close, window, sk, sd)
                c1, c2 = next_color(), next_color()
                series_out.append({"id": "stoch_k", "indicator_id": ind_id, "label": "%K", "pane": pane, "color": c1, "points": _series_points(times, vals["k"])})
                series_out.append({"id": "stoch_d", "indicator_id": ind_id, "label": "%D", "pane": pane, "color": c2, "points": _series_points(times, vals["d"])})
                crosses_out.extend(_crosses(times, vals["k"], vals["d"], "Stoch"))
            elif ind_id == "dmi":
                window = int(_param(params, "window", 14))
                vals = dmi_adx(high, low, close, window)
                c1, c2, c3 = next_color(), next_color(), next_color()
                series_out.append({"id": "dmi_plus", "indicator_id": ind_id, "label": "+DI", "pane": pane, "color": c1, "points": _series_points(times, vals["plus_di"])})
                series_out.append({"id": "dmi_minus", "indicator_id": ind_id, "label": "−DI", "pane": pane, "color": c2, "points": _series_points(times, vals["minus_di"])})
                series_out.append({"id": "dmi_adx", "indicator_id": ind_id, "label": "ADX", "pane": pane, "color": c3, "points": _series_points(times, vals["adx"])})
                crosses_out.extend(_crosses(times, vals["plus_di"], vals["minus_di"], "+DI/−DI"))
            elif ind_id == "bbands":
                window = int(_param(params, "window", 20))
                num_std = float(_param(params, "num_std", 2.0))
                vals = bollinger(close, window, num_std)
                c1, c2, c3 = next_color(), next_color(), next_color()
                series_out.append({"id": "bb_mid", "indicator_id": ind_id, "label": "布林中轨", "pane": pane, "color": c1, "points": _series_points(times, vals["mid"])})
                series_out.append({"id": "bb_upper", "indicator_id": ind_id, "label": "布林上轨", "pane": pane, "color": c2, "points": _series_points(times, vals["upper"])})
                series_out.append({"id": "bb_lower", "indicator_id": ind_id, "label": "布林下轨", "pane": pane, "color": c3, "points": _series_points(times, vals["lower"])})
            elif ind_id == "ichimoku":
                conversion = int(_param(params, "conversion", 9))
                base = int(_param(params, "base", 26))
                span_b = int(_param(params, "span_b", 52))
                shift_cloud = int(_param(params, "shift_cloud", 0)) == 1
                if shift_cloud:
                    warnings.append("一目均衡表云层前移属于传统画法，含位移展示，不应当作无未来信息的交易信号。")
                vals = ichimoku(high, low, conversion, base, span_b, shift_cloud=shift_cloud)
                for key, label in [("conversion", "转换线"), ("base", "基准线"), ("span_a", "云层A"), ("span_b", "云层B")]:
                    series_out.append({"id": f"ichi_{key}", "indicator_id": ind_id, "label": label, "pane": pane, "color": next_color(), "points": _series_points(times, vals[key]), "uses_future": shift_cloud and key.startswith("span")})
                crosses_out.extend(_crosses(times, vals["conversion"], vals["base"], "转换/基准"))
            elif ind_id == "supertrend_sar_donchian":
                st_window = int(_param(params, "st_window", 7))
                st_mult = float(_param(params, "st_mult", 3.0))
                show_sar = int(_param(params, "show_sar", 0)) == 1
                don_w = int(_param(params, "donchian", 0))
                st = supertrend(high, low, close, st_window, st_mult)
                series_out.append({"id": f"supertrend_{st_window}_{st_mult}", "indicator_id": ind_id, "label": f"SuperTrend {st_window}×{st_mult}", "pane": pane, "color": next_color(), "points": _series_points(times, st["supertrend"])})
                # treat direction flip as cross-like markers
                dirs = st["direction"].to_numpy(dtype=float)
                for i in range(1, len(times)):
                    if np.isnan(dirs[i - 1]) or np.isnan(dirs[i]):
                        continue
                    if dirs[i - 1] <= 0 < dirs[i]:
                        crosses_out.append({"time": times[i], "kind": "bullish", "label": "SuperTrend 翻多", "direction": "up"})
                    elif dirs[i - 1] >= 0 > dirs[i]:
                        crosses_out.append({"time": times[i], "kind": "bearish", "label": "SuperTrend 翻空", "direction": "down"})
                if show_sar:
                    sar = parabolic_sar(high, low, close)
                    series_out.append({"id": "psar", "indicator_id": ind_id, "label": "抛物线 SAR", "pane": pane, "color": next_color(), "style": "dots", "points": _series_points(times, sar)})
                if don_w > 0:
                    don = donchian(high, low, don_w)
                    series_out.append({"id": f"don_upper_{don_w}", "indicator_id": ind_id, "label": f"唐奇安上 {don_w}", "pane": pane, "color": next_color(), "points": _series_points(times, don["upper"])})
                    series_out.append({"id": f"don_lower_{don_w}", "indicator_id": ind_id, "label": f"唐奇安下 {don_w}", "pane": pane, "color": next_color(), "points": _series_points(times, don["lower"])})
            else:
                warnings.append(f"未实现: {ind_id}")
        except Exception as exc:  # pragma: no cover
            warnings.append(f"{ind_id} 计算失败: {exc}")

    return {"series": series_out, "crosses": crosses_out, "warnings": warnings}
