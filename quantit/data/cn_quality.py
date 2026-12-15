"""Auditable CN financial snapshots and valuation panels; no price-only fallback.

Main financial indicators follow AkShare's documented Eastmoney schema. The
later of notice/update dates is used, with a one-calendar-day publication lag.
This is conservative announcement alignment, NOT a historical-vintage database.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
import shutil
from pathlib import Path
import tempfile

import numpy as np
import pandas as pd
import requests

from quantit.data.cn_quality_pool import CANDIDATES, POOL_VERSION


def data_root() -> Path:
    return Path(os.environ.get("QUANTIT_CN_QUALITY_DIR", str(Path.home() / ".quantit/cn_quality")))


def atomic_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
        tmp = Path(f.name)
    tmp.replace(path)


def financial_events(rows: list[dict], model: str) -> pd.DataFrame:
    """Reconstruct financial features only when all constituent reports are known."""
    f = pd.DataFrame(rows)
    if f.empty or not {"NOTICE_DATE", "REPORT_DATE"} <= set(f):
        return pd.DataFrame()
    for col in ("NOTICE_DATE", "UPDATE_DATE", "REPORT_DATE"):
        if col not in f:
            f[col] = pd.NaT
        f[col] = pd.to_datetime(f[col], errors="coerce")
    # Missing publication dates cannot be guessed from report period ends.
    f = f.dropna(subset=["NOTICE_DATE", "REPORT_DATE"])
    f["available"] = f[["NOTICE_DATE", "UPDATE_DATE"]].max(axis=1) + pd.Timedelta(days=1)
    keys = ["PARENTNETPROFIT", "KCFJCXSYJLR", "EPSJB", "EPSKCJB", "BPS", "ROEJQ", "ROIC", "MGJYXJJE", "ZCFZL",
            "KCFJCXSYJLRTZ", "TOTALOPERATEREVETZ", "NONPERLOAN", "BLDKBBL", "HXYJBCZL"]
    for col in keys:
        f[col] = pd.to_numeric(f.get(col, pd.Series(index=f.index, dtype=float)), errors="coerce")
    # Some quarterly feeds omit core EPS but disclose core/total profit. Use
    # the same period's weighted-share basis; never mix per-share figures across
    # different capital structures when constructing TTM earnings.
    derived_eps = f.EPSJB * f.KCFJCXSYJLR / f.PARENTNETPROFIT.where(f.PARENTNETPROFIT != 0)
    f["EPSKCJB"] = f.EPSKCJB.fillna(derived_eps)
    events = []
    for date in sorted(f.available.unique()):
        known = f[f.available <= date].sort_values(["REPORT_DATE", "available"]).drop_duplicates("REPORT_DATE", keep="last")
        latest = known.iloc[-1]
        annual = known[known.REPORT_DATE.dt.month.eq(12)].tail(5)
        reasons = []
        complete = len(annual) == 5 and annual.REPORT_DATE.dt.year.diff().dropna().eq(1).all()
        if not complete:
            reasons.append("缺少连续五年已披露年报")
        roe_floor = 8.0 if model in {"bank", "utility"} else 10.0
        required = ["EPSKCJB", "ROEJQ"] + ([] if model == "bank" else ["MGJYXJJE", "ZCFZL"])
        if annual[required].isna().any().any():
            reasons.append("年度质量指标缺失")
        if not annual.EPSKCJB.gt(0).all():
            reasons.append("五年扣非盈利不连续")
        roe = float(annual.ROEJQ.median()) if len(annual) else np.nan
        if not np.isfinite(roe) or roe < roe_floor:
            reasons.append("长期资本回报不足")
        if len(annual) >= 5:
            roe_instability = annual.ROEJQ.std() / abs(roe) if roe else np.inf
            if roe_instability > .6:
                reasons.append("资本回报波动过大")
            core_growth = annual.KCFJCXSYJLR.pct_change(fill_method=None)
            if core_growth.lt(-.25).sum() >= 2:
                reasons.append("五年内多次扣非盈利大幅收缩")
        if model == "bank":
            bank_fields = [latest.NONPERLOAN, latest.BLDKBBL, latest.HXYJBCZL]
            if not np.isfinite(bank_fields).all():
                reasons.append("银行资产质量/资本数据缺失")
            elif latest.NONPERLOAN > 2 or latest.BLDKBBL < 150 or latest.HXYJBCZL < 10:
                reasons.append("银行资产质量或资本未达标")
        else:
            if annual.MGJYXJJE.gt(0).sum() < 4:
                reasons.append("经营现金流缺乏持续性")
            conversion = annual.MGJYXJJE.sum() / annual.EPSJB.sum() if annual.EPSJB.sum() > 0 else 0
            if conversion < .8:
                reasons.append("现金转化率不足")
            if not np.isfinite(latest.ZCFZL) or latest.ZCFZL > (80 if model == "utility" else 75):
                reasons.append("负债水平过高或缺失")
        growth = latest.KCFJCXSYJLRTZ
        if not np.isfinite(growth):
            reasons.append("最新扣非增长缺失")
        elif growth < -35:
            reasons.append("最新扣非利润大幅恶化")
        if np.isfinite(latest.TOTALOPERATEREVETZ) and latest.TOTALOPERATEREVETZ < -20:
            reasons.append("最新收入大幅恶化")
        period = latest.REPORT_DATE
        def ttm(col):
            if period.month == 12:
                return float(latest[col])
            prev_annual = known[known.REPORT_DATE.eq(pd.Timestamp(period.year - 1, 12, 31))]
            prev_same = known[known.REPORT_DATE.eq(period - pd.DateOffset(years=1))]
            if prev_annual.empty or prev_same.empty:
                return np.nan
            return float(latest[col] + prev_annual.iloc[-1][col] - prev_same.iloc[-1][col])
        profit_ttm = ttm("KCFJCXSYJLR")
        shares = latest.PARENTNETPROFIT / latest.EPSJB if latest.EPSJB > 0 else np.nan
        eps = profit_ttm / shares if np.isfinite(shares) and shares > 0 and np.isfinite(profit_ttm) else ttm("EPSKCJB")
        if not np.isfinite(eps) or eps <= 0:
            reasons.append("扣非TTM盈利无效")
        events.append({"available": pd.Timestamp(date), "report_date": period,
                       "quality_ok": not reasons, "quality_reason": "；".join(reasons) or "五年盈利/现金流及行业财务门槛通过",
                       "roe_5y": roe, "eps_ttm": eps, "bps": float(latest.BPS),
                       "annual_years": len(annual), "profit_yoy": float(growth),
                       "quality_score": float(np.clip(roe / 25, 0, 1)) if np.isfinite(roe) else 0.0})
    return pd.DataFrame(events).set_index("available") if events else pd.DataFrame()


def yahoo_prices(payload: dict) -> pd.DataFrame:
    result = payload["chart"]["result"][0]
    if result.get("meta", {}).get("dataGranularity", "1d") != "1d":
        raise ValueError("Provider returned non-daily bars despite interval=1d")
    idx = pd.to_datetime(result["timestamp"], unit="s", utc=True).tz_convert("Asia/Shanghai").tz_localize(None).normalize()
    f = pd.DataFrame(result["indicators"]["quote"][0], index=idx)
    f["signal_close"] = result["indicators"]["adjclose"][0]["adjclose"]
    f["dividends"], f["stock_splits"] = 0.0, 1.0
    for key, col in [("dividends", "dividends"), ("splits", "stock_splits")]:
        for e in result.get("events", {}).get(key, {}).values():
            date = pd.Timestamp(e["date"], unit="s", tz="UTC").tz_convert("Asia/Shanghai").tz_localize(None).normalize()
            if date in f.index:
                f.loc[date, col] = e["amount"] if key == "dividends" else e["numerator"] / e["denominator"]
    # Yahoo OHLC and dividends are split-adjusted. Restore nominal units for
    # accounting multiples and fills; keep adjusted close only for returns.
    future = f.stock_splits.iloc[::-1].cumprod().iloc[::-1] / f.stock_splits
    f[["open", "high", "low", "close"]] = f[["open", "high", "low", "close"]].mul(future, axis=0)
    f["dividends"] *= future
    f["volume"] /= future
    return f.dropna(subset=["open", "close", "signal_close"]).sort_index().loc[lambda x: ~x.index.duplicated()]


def build_panel(prices: pd.DataFrame, events: pd.DataFrame, model: str) -> pd.DataFrame:
    p = prices.copy().sort_index()
    if events.empty:
        p["quality_ok"], p["quality_reason"] = False, "财务数据缺失"
        return p
    p.index.name = "date"
    p = pd.merge_asof(p.reset_index(), events.reset_index().sort_values("available"), left_on="date", right_on="available", direction="backward").set_index("date")
    p["financial_fresh"] = (p.index.to_series() - p.report_date).dt.days.le(240)
    p["quality_ok"] = p.quality_ok.fillna(False).astype(bool)
    p["quality_reason"] = p.quality_reason.fillna("尚无五年财务证据")
    anchor = p.bps if model == "bank" else p.eps_ttm
    p["multiple"] = p.close / anchor.where(anchor > 0)
    # Every rolling reference ends at t-1; current cheapness never alters its own benchmark.
    history = p.multiple.where(p.multiple > 0).shift(1).rolling(1260, min_periods=504)
    median = history.median()
    ceiling = 1.5 if model == "bank" else (25.0 if model == "utility" else 30.0)
    p["fair_multiple"] = median.clip(upper=ceiling)
    p["fair_value"] = anchor * p.fair_multiple
    p["discount"] = 1 - p.close / p.fair_value
    p["upside"] = p.fair_value / p.close - 1
    p["valuation_spread"] = history.quantile(.8) / history.quantile(.2) - 1
    signal = p.signal_close if "signal_close" in p else p.close
    returns = signal.pct_change(fill_method=None)
    p["volatility"] = returns.rolling(126, min_periods=100).std() * np.sqrt(242)
    p["stable"] = signal.ge(signal.rolling(20).mean()) & signal.pct_change(5, fill_method=None).ge(0)
    p["hype_frequency"] = returns.abs().ge(.095).rolling(1260, min_periods=504).mean()
    p["hot"] = p.hype_frequency.gt(.015) | (signal.pct_change(20, fill_method=None) > .25) | ((p.volume / p.volume.shift(1).rolling(60).median() > 3) & (returns.abs() > .07))
    p["liquid"] = (p.close * p.volume).rolling(60, min_periods=40).median().ge(20_000_000)
    # Detect unexplained discontinuities; never manufacture a split to repair them.
    p["price_valid"] = p.close.gt(0) & p.signal_close.gt(0) & (returns.abs().rolling(20).max() < .25)
    return p


def load_panels(root: Path | None = None, snapshot: dict | None = None) -> dict[str, pd.DataFrame]:
    root = root or data_root()
    pointer = root / "current.json"
    if snapshot is None and not pointer.exists():
        return {}
    info = snapshot if snapshot is not None else json.loads(pointer.read_text())
    snapshot = root / "snapshots" / info["snapshot"]
    return {s: pd.read_parquet(snapshot / "panels" / f"{s}.parquet") for s in info["symbols"]
            if (snapshot / "panels" / f"{s}.parquet").exists()}


def refresh(root: Path | None = None, symbols=None, end: str | None = None) -> dict:
    root = root or data_root()
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%S%fZ")
    dest = root / "snapshots" / stamp
    (dest / "source").mkdir(parents=True)
    (dest / "panels").mkdir()
    cutoff = pd.Timestamp(end or now.date().isoformat())
    names = list(symbols or CANDIDATES)
    previous = sorted((root / "snapshots").glob("*/manifest.json"))
    inherited = {}
    if previous:
        old = json.loads(previous[-1].read_text())
        if old.get("end") == str(cutoff.date()) and old.get("fetched_at", "")[:10] == now.date().isoformat():
            for sym, detail in old.get("symbols", {}).items():
                raw_path = previous[-1].parent / "source" / f"{sym}-prices.json"
                granularity = json.loads(raw_path.read_text())["chart"]["result"][0].get("meta", {}).get("dataGranularity") if raw_path.exists() else None
                if sym in names and granularity == "1d":
                    inherited[sym] = detail
                    for part in ("source", "panels"):
                        for file in (previous[-1].parent / part).glob(f"{sym}*"):
                            shutil.copy2(file, dest / part / file.name)
    def one(symbol):
        if symbol in inherited:
            finances = json.loads((dest / "source" / f"{symbol}-financial.json").read_text())
            price_json = json.loads((dest / "source" / f"{symbol}-prices.json").read_text())
            model = CANDIDATES[symbol]["model"]
            panel = build_panel(yahoo_prices(price_json).loc[:cutoff], financial_events(finances["result"]["data"], model), model)
            panel.to_parquet(dest / "panels" / f"{symbol}.parquet")
            return symbol, inherited[symbol], None
        try:
            code = symbol.replace(".SS", ".SH")
            params = {"type": "RPT_F10_FINANCE_MAINFINADATA", "sty": "APP_F10_MAINFINADATA", "filter": f'(SECUCODE="{code}")',
                      "p": 1, "ps": 200, "sr": -1, "st": "REPORT_DATE", "source": "HSF10", "client": "PC"}
            r = requests.get("https://datacenter.eastmoney.com/securities/api/data/get", params=params, timeout=25)
            r.raise_for_status()
            finances = r.json()
            rows = finances.get("result", {}).get("data", [])
            if not rows:
                raise ValueError("Empty financial response")
            price_json = None
            last_error = None
            for host in ("query1", "query2"):
                try:
                    r = requests.get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{symbol}",
                        params={"range": "10y", "interval": "1d", "events": "div,splits"},
                        headers={"User-Agent": "Mozilla/5.0"}, timeout=25)
                    r.raise_for_status()
                    price_json = r.json()
                    break
                except requests.RequestException as exc:
                    last_error = exc
            if price_json is None:
                raise last_error
            for label, data in [("financial", finances), ("prices", price_json)]:
                atomic_json(dest / "source" / f"{symbol}-{label}.json", data)
            model = CANDIDATES[symbol]["model"]
            events = financial_events(rows, model)
            prices = yahoo_prices(price_json).loc[:cutoff]
            if prices.empty:
                raise ValueError("Empty prices")
            panel = build_panel(prices, events, model)
            panel.to_parquet(dest / "panels" / f"{symbol}.parquet")
            return symbol, {"bars": len(panel), "first": str(panel.index.min().date()), "last": str(panel.index.max().date()),
                            "financial_reports": len(rows)}, None
        except Exception as exc:
            return symbol, None, f"{type(exc).__name__}: {exc}"
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(one, names))
    good = {s: detail for s, detail, error in results if error is None}
    failures = {s: error for s, detail, error in results if error is not None}
    hashes = {str(p.relative_to(dest)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((dest / "source").glob("*.json"))}
    manifest = {"snapshot": stamp, "pool_version": POOL_VERSION, "fetched_at": now.isoformat(), "end": str(cutoff.date()),
                "symbols": good, "errors": failures, "sha256": hashes,
                "limitations": ["Current candidate list: survivor/selection bias", "Latest vendor financial snapshot, not archival vintages; later notice/update date plus one day used", "Per-share TTM may be affected by capital changes; requires filing verification", "Yahoo prices/actions require independent validation"]}
    atomic_json(dest / "manifest.json", manifest)
    # Partial failures must not silently remove names from an existing trading snapshot.
    if not failures and set(good) == set(CANDIDATES):
        atomic_json(root / "current.json", manifest)
    return manifest
