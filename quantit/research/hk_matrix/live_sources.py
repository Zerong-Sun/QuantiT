"""Independent, date-keyed inputs for the HK shadow study. No brokerage access."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import Lock
import time

import exchange_calendars as xc
import numpy as np
import pandas as pd
import requests

from . import data

HK = "Asia/Hong_Kong"
COLUMNS = ["open", "high", "low", "close", "volume"]
SINA = "https://finance.sina.com.cn/stock/hkstock/"
CSI = "https://finance.sina.com.cn/realstock/company/sh000300/hisdata/klc_kl.js"
_DECODER = Lock()


def date_key(day):
    if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", day):
        raise ValueError("Use an ISO HK trading date")
    d = pd.Timestamp(day)
    cal = xc.get_calendar("XHKG")
    if not cal.is_session(d):
        raise ValueError("Not a Hong Kong trading session")
    if pd.Timestamp.now(tz=HK) < cal.session_close(d) + pd.Timedelta(minutes=20):
        raise ValueError("HK close is not yet available")
    return d


def folder(root, day):
    return Path(root) / data.FOLDER / "forward/inputs" / day


def save(path, body):
    """Concurrent attempts can share a completed input but cannot replace it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(body)
    try:
        os.link(tmp.name, path)
    except FileExistsError:
        pass
    finally:
        Path(tmp.name).unlink()


def get(url, params=None):
    r = requests.get(url, params=params, timeout=(6, 15))
    r.raise_for_status()
    return r.content


def _sina_history(url):
    # Use the installed parser with the quote payload as a string argument.
    # Never execute downloaded JavaScript, including the adjustment response.
    from akshare.stock.stock_hk_sina import MiniRacer, hk_js_decode

    payload = get(url).decode("ascii", errors="replace").split('=', 1)[1].split(';', 1)[0]
    # V8's first initialization must be serialized across worker threads.
    with _DECODER:
        js = MiniRacer()
        js.eval(hk_js_decode)
        rows = js.call("d", json.loads(payload))
    bars = pd.DataFrame(rows).set_index("date")[COLUMNS].astype(float)
    bars.index = pd.to_datetime(bars.index, utc=True).tz_localize(None).normalize()
    if not bars.index.is_unique or not bars.index.is_monotonic_increasing:
        raise ValueError("Invalid Sina history")
    return bars


def _adjust(raw, factors, asof):
    """Rebase the entire window at asof. Later ex-dates must not rescale the pair."""
    rates = pd.Series([float(r["f"]) for r in factors],
                      index=pd.to_datetime([r["d"] for r in factors])).sort_index().loc[:asof]
    if (rates.empty or not rates.index.is_unique or not np.isfinite(rates).all()
            or (rates <= 0).any()):
        raise ValueError("Invalid Sina forward adjustments")
    frame = raw.loc[:asof].tail(370).copy()
    scale = rates.reindex(frame.index, method="ffill") / rates.iloc[-1]
    frame[COLUMNS[:4]] = frame[COLUMNS[:4]].mul(scale, axis=0).round(4)
    return frame


def _stock(code, asof):
    raw = _sina_history(SINA + code + "/klc2_kl.js")
    try:
        payload = get(SINA + code + "/qfq.js").decode("utf-8").splitlines()[0]
    except requests.HTTPError as exc:
        # 0823.HK is a REIT. Both vendors supply only unadjusted bars,
        # matching the research snapshot. Never silently switch another name.
        if code != "00823" or exc.response.status_code != 404:
            raise
        url = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=hk00823,day,,,370,qfq"
        other = json.loads(get(url))["data"]["hk00823"]
        dates = pd.Series({r[0]: float(r[2]) for r in other["day"]})
        dates.index = pd.to_datetime(dates.index)
        f = raw.loc[:asof].tail(370)
        overlap = dates.reindex(f.index)
        if (overlap.count() < 252 or not np.isclose(overlap.iloc[-1], f.close.iloc[-1])
                or not np.allclose(overlap.dropna(), f.close[overlap.notna()], atol=1e-4)):
            raise ValueError("0823.HK inconsistent reference")
        f.attrs["basis"] = "raw_cross_checked"
        return f
    label, text = payload.split("=", 1)
    factors = json.loads(text.rstrip(";"))
    if label.strip() != f"var hk{code}qfq" or int(factors["total"]) != len(factors["data"]):
        raise ValueError("Invalid Sina adjustment header")
    return _adjust(raw, factors["data"], asof)


def _download(symbol, asof):
    if symbol == "HSI":
        frame = _sina_history(SINA + "HSI/klc2_kl.js").loc[:asof].tail(370)
    elif symbol == "CSI":
        frame = _sina_history(CSI).loc[:asof].tail(370)
    else:
        frame = _stock(symbol[:4].zfill(5), asof)
    return _validated(frame, symbol, asof)


def _validated(frame, symbol, asof):
    if (not isinstance(frame.index, pd.DatetimeIndex) or frame.index.tz is not None
            or not frame.index.is_unique or not frame.index.is_monotonic_increasing
            or not frame.index.equals(frame.index.normalize())
            or not frame.columns.is_unique or not set(COLUMNS).issubset(frame)):
        raise ValueError(f"{symbol} invalid daily history")
    frame = frame[COLUMNS]
    latest = asof
    if symbol == "CSI":
        cal = xc.get_calendar("XSHG")
        if asof <= cal.last_session.tz_localize(None):
            latest = cal.date_to_session(asof, direction="previous")
        elif not frame.empty and asof-pd.Timedelta(days=12) <= frame.index[-1] <= asof:
            latest = frame.index[-1]
    if frame.empty or frame.index[-1] != latest.tz_localize(None):
        raise ValueError(f"{symbol} daily bars not updated to {latest.date()}")
    # Use the same validity filter as the training bars. The index feed
    # rounds the high and low to cents but sends extra decimals on closes.
    eps = .005 if symbol == "HSI" else 1e-6
    valid = ((frame.low > 0) & (frame.low-eps <= frame[["open", "close"]].min(axis=1))
             & (frame.high+eps >= frame[["open", "close"]].max(axis=1)))
    valid &= np.isfinite(frame.values).all(axis=1) & (frame.volume >= 0)
    if not valid.iloc[-1]:
        raise ValueError(f"{symbol} invalid OHLCV")
    return frame.loc[valid]


def quote(folder, asof, symbol):
    if not re.fullmatch(r"\d{4}\.HK|HSI|CSI", symbol):
        raise ValueError("Invalid HK stock identifier")
    path = folder / "daily" / f"{symbol}.parquet"
    if not path.exists():
        for attempt in range(2):
            try:
                frame = _download(symbol, asof)
                save(path, frame.to_parquet())
                break
            except (ValueError, KeyError, IndexError, requests.RequestException):
                if attempt:
                    raise
                time.sleep(.5)
    # A concurrent fetch may have won the link. Validate the actual pinned file.
    return _validated(pd.read_parquet(BytesIO(path.read_bytes())), symbol, asof)


def quotes(folder, asof, symbols):
    def job(symbol):
        try:
            return quote(folder, asof, symbol)
        except Exception as e:
            raise ValueError(f"HK daily quote unavailable: {symbol} ({str(e)[:90]})") from e

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(job, symbols))
    return dict(zip(symbols, results))


def macro_frame(root, cache, dates, csi):
    from quantit.observatory import sources
    from quantit.observatory.catalog import SERIES
    from quantit.research.strategy_lab import macro

    path = cache / "macro.parquet"
    if path.exists():
        return pd.read_parquet(path).reindex(dates)
    frames = []
    hk = pd.DataFrame(json.loads(get(data.HKMA, {"pagesize": 600}))["result"]["records"])
    hk = data.lagged(hk[["end_of_date", "disc_win_base_rate", "hibor_fixing_1m", "closing_balance"]],
                     "end_of_date", 2, dates, 10)
    hk.columns = ["base", "hibor", "balance"]
    frames.append(hk)
    params = dict(reportName="RPTA_WEB_RATE", columns="TRADE_DATE,LPR1Y,LPR5Y",
                  sortColumns="TRADE_DATE", sortTypes="-1", pageSize=36)
    rates = pd.DataFrame(json.loads(get(data.LPR, params))["result"]["data"])
    frames.append(data.lagged(rates, "TRADE_DATE", 7, dates, 45))
    for key in ["cn_pmi", "cn_m2"]:
        ref = root / f"observatory/series/{key}.json"
        body = pd.DataFrame(json.loads(ref.read_bytes())["observations"]) if ref.exists() else None
        if body is None or pd.Timestamp(body.date.max()) < dates[-1]-pd.Timedelta(days=60):
            meta = SERIES[key]
            blob, _, _ = sources.download_dataset(meta["provider"], meta["dataset"])
            values = sources.parse_series(meta, blob)
            body = values.rename("value").rename_axis("date").reset_index()
        frames.append(data.lagged(body[["date", "value"]], "date", 45, dates, 50)
                      .rename(columns={"value": key}))
    for key in ["effr", "vix", "DGS10", "DGS2"]:
        url = macro.SOURCES[key].replace("2026-12-18", str(dates[-1].date()))
        raw = macro.parse(key, get(url))
        raw["available"] = raw.index + pd.Timedelta(days=5)
        frames.append(data.lagged(raw, "available", 0, dates, 12))
    frames.append(csi.close.reindex(dates, method="ffill", tolerance=pd.Timedelta(days=12)).rename("csi"))
    whole = pd.concat(frames, axis=1).astype(float)
    whole["hibor"] = whole.hibor.ffill(limit=3)
    stale = whole.tail(64).isna().any()
    if stale.any() or not np.isfinite(whole.tail(64)).all().all():
        raise ValueError(f"Stale macro observations: {stale[stale].index.tolist()}")
    save(path, whole.to_parquet())
    return pd.read_parquet(path).reindex(dates)
