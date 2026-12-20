"""Close-of-session US equity exposure signals for the frozen fourth-round replay.

No portfolio returns enter the fit. Only relative returns and ratios use SPY's
adjusted history, so a common subsequent dividend adjustment cancels out.
"""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from quantit.research import equity_data
from . import vx_v3


START, END = "2019-12-30", "2026-11-30"
HORIZON = 10
BUDGET = 0.14
FEATURES = [
    "vol5", "vol20", "vol60", "downside20", "ret1", "ret5", "ret20",
    "drawdown20", "trend", "vix", "term_ratio", "vix_change5",
]
FOREST = dict(n_estimators=128, min_samples_leaf=30, max_features=0.7, random_state=42, n_jobs=1)
SCORING = {"validation": ("2019-12-31", "2023-11-30"), "test": ("2023-12-29", END)}


def _load_market(root: Path):
    """Seal the three source snapshots locally. Never silently refresh a sealed dataset."""
    import exchange_calendars as xc
    import requests

    cache = root / "round4" / "signals"
    cache.mkdir(parents=True, exist_ok=True)
    manifest = cache / "sources.json"
    sessions = xc.get_calendar("XNYS", start="2009-12-01", end="2026-12-31").sessions_in_range(
        "2010-01-04", END
    ).tz_localize(None)
    sources, market, artifacts = [], {}, {}
    for symbol in ("SPY", "VIX", "VIX3M"):
        is_spy = symbol == "SPY"
        url = equity_data.URL.format(symbol) if is_spy else vx_v3.SOURCES[symbol]
        file = cache / ("SPY.json" if is_spy else f"{symbol}.csv")
        if manifest.exists() or file.exists():
            blob = file.read_bytes()
        elif is_spy:
            response = requests.get(url, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
            response.raise_for_status()
            blob = response.content
        else:
            blob = (root / "round3" / "futures" / "raw" / file.name).read_bytes()
        values = equity_data._yahoo(blob, symbol).close if is_spy else vx_v3.parse_close(symbol, blob)
        market[symbol] = values.reindex(sessions)
        if not np.isfinite(market[symbol]).all() or (market[symbol] <= 0).any():
            raise ValueError(f"Missing or invalid {symbol} on XNYS sessions")
        sources.append(dict(symbol=symbol, url=url, sha256=sha256(blob).hexdigest(),
                            start=str(values.index[0].date()), end=str(values.index[-1].date()),
                            rows=len(values)))
        artifacts[file] = blob
    if manifest.exists():
        if json.loads(manifest.read_bytes()) != sources:
            raise ValueError("Risk source hashes differ from the frozen snapshot")
    else:
        artifacts[manifest] = json.dumps(sources, indent=2, sort_keys=True).encode()
        with TemporaryDirectory(dir=cache) as tmp:
            for destination, content in artifacts.items():
                path = Path(tmp) / destination.name
                path.write_bytes(content)
                path.replace(destination)
    return pd.DataFrame(market), sources


def _volatility(returns, days):
    return np.sqrt(252 * returns.pow(2).rolling(days).mean())


def _features(market):
    """Use SPY through today's close and Cboe indices through yesterday's session."""
    if (not market.index.is_monotonic_increasing or not market.index.is_unique
            or not np.isfinite(market.values).all() or (market <= 0).any().any()):
        raise ValueError("Invalid market panel")
    spy = market.SPY
    ret = spy.pct_change(fill_method=None)
    vix = market.VIX.shift(1)
    return pd.DataFrame(dict(
        spy=spy, vol5=_volatility(ret, 5), vol20=_volatility(ret, 20), vol60=_volatility(ret, 60),
        downside20=_volatility(ret.clip(upper=0), 20), ret1=ret,
        ret5=spy.pct_change(5, fill_method=None), ret20=spy.pct_change(20, fill_method=None),
        drawdown20=spy / spy.rolling(20).max() - 1, trend=spy / spy.rolling(200).mean() - 1,
        vix=vix, term_ratio=vix / market.VIX3M.shift(1), vix_change5=vix.pct_change(5, fill_method=None),
        below5=spy < spy.rolling(5).mean(), below20=spy < spy.rolling(20).mean(),
    )).iloc[199:]


def _labels(features):
    """RMS of r[t+1] through r[t+10], with its explicit last observation date."""
    return pd.DataFrame(dict(
        realized=_volatility(features.ret1, HORIZON).shift(-HORIZON),
        mature=features.index.to_series().shift(-HORIZON),
    ))


def _forecast(features, labels, start):
    from sklearn.ensemble import ExtraTreesRegressor

    if not features.index.equals(labels.index) or not np.isfinite(features[FEATURES]).all().all():
        raise ValueError("Misaligned or incomplete risk features")
    signals = features.loc[start:]
    forecast = pd.Series(index=signals.index, dtype=float)
    folds = []
    for year, block in signals.groupby(signals.index.year):
        cutoff = pd.Timestamp(year=int(year), month=1, day=1)
        train = labels.loc[labels.mature < cutoff]
        if len(train) < 252 or (train.index >= train.mature).any():
            raise ValueError("Insufficient or invalid matured training labels")
        model = ExtraTreesRegressor(**FOREST)
        model.fit(features.loc[train.index, FEATURES], train.realized)
        forecast.loc[block.index] = model.predict(block[FEATURES])
        folds.append(dict(year=int(year), train_rows=len(train), rows=len(block),
                          train_start=str(train.index[0].date()), train_end=str(train.index[-1].date()),
                          label_end=str(train.mature.max().date()), predict_start=str(block.index[0].date()),
                          predict_end=str(block.index[-1].date()),
                          importance=dict(zip(FEATURES, model.feature_importances_.tolist()))))
    if forecast.empty or not np.isfinite(forecast).all() or (forecast <= 0).any():
        raise ValueError("No usable forecast")
    return forecast, folds


def _size(x, forecast):
    """Targets before any execution band. A recovered moving average removes its cap."""
    if not forecast.index.equals(x.index):
        raise ValueError("Misaligned exposure forecast")
    out = x[["spy", "vol20", "vix", "trend"]].assign(forecast=forecast)
    out["vol"] = (BUDGET / x.vol20).clip(0.1, 1)
    blended = BUDGET / (0.6 * x.vol20 + 0.4 * x.vol5)
    cap = pd.Series(1.0, index=x.index)
    cap.loc[(x.trend < 0) & x.below20] = 0.50
    cap.loc[(x.drawdown20 <= -0.08) & x.below5] = 0.25
    out["trend_vol"] = blended.clip(0.1, cap)
    out["learned"] = (BUDGET / forecast).clip(0.1, 1)
    if not np.isfinite(out.values).all():
        raise ValueError("Invalid exposure signal")
    return out.rename_axis("date")


def _quality(signals, labels, first, last):
    """Descriptive errors for overlapping forecasts fully matured within this stage."""
    observed = labels.loc[first:last]
    observed = observed.loc[observed.mature <= last]
    if observed.empty:
        raise ValueError("No matured forecasts to score")
    errors = signals.loc[observed.index, ["forecast", "vol20"]].sub(observed.realized, axis=0)
    mae = errors.abs().mean()
    rmse = np.sqrt(errors.pow(2).mean())
    return dict(n=len(observed), mae=float(mae.forecast), vol20_mae=float(mae.vol20),
                rmse=float(rmse.forecast), vol20_rmse=float(rmse.vol20))


def build_signals(root: Path) -> tuple[pd.DataFrame, dict]:
    """Return unbuffered, unshifted daily close signals and an audit trail. Trade next open."""
    market, sources = _load_market(root)
    features = _features(market)
    labels = _labels(features)
    forecast, folds = _forecast(features, labels, START)
    signals = _size(features.loc[START:], forecast)
    quality = {k: _quality(signals, labels, *dates) for k, dates in SCORING.items()}
    return signals, dict(
        sources=sources, features=FEATURES, folds=folds, quality=quality, model="ExtraTreesRegressor",
        parameters=FOREST, horizon=HORIZON, budget=BUDGET, lag_sessions={"SPY": 0, "VIX": 1, "VIX3M": 1},
        start=str(market.index[0].date()), end=str(market.index[-1].date()), sessions=len(market),
    )
