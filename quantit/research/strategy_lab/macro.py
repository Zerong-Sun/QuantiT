"""Public market data and policy changes, with explicit observation/eligibility dates."""
from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from quantit.observatory.catalog import FRENCH_URL
from quantit.observatory.sources import french_frame, get_bytes

ROOT = Path.home() / ".quantit/strategy-lab"
SOURCES = {
    "effr": "https://markets.newyorkfed.org/api/rates/unsecured/effr/search.csv?startDate=2000-01-01&endDate=2026-12-18",
    "DGS2": "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS2",
    "DGS10": "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10",
    "vix": "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv",
    "ff5": FRENCH_URL,
}
LABELS = {
    "vix": "VIX 收盘", "slope": "美债十年减两年利差", "shock": "两年美债 21 期变化",
    "policy": "政策利率上限 63 期净变化", "Mkt-RF": "市场超额", "SMB": "规模",
    "HML": "价值", "RMW": "盈利", "CMA": "投资",
}
STYLES = list(LABELS)[4:]


def parse(key, content):
    """Dates on the source, rates in percentage points. No backward fill."""
    if key == "ff5":
        data = french_frame(content)[STYLES]
        data.index += pd.offsets.MonthEnd(0)
        if not data.index.equals(pd.date_range(data.index.min(), data.index.max(), freq="ME")):
            raise ValueError("French factor calendar has gaps")
    else:
        raw = pd.read_csv(io.BytesIO(content), index_col=0, parse_dates=[0], na_values=["."])
        if key == "effr":
            if not raw["Rate Type"].eq("EFFR").all():
                raise ValueError("Unexpected NY Fed rate")
            upper = raw["Target Rate To (%)"]
            if upper[raw.index >= "2008-12-16"].isna().any():
                raise ValueError("Missing target range")
            data = upper.fillna(raw["Target Rate From (%)"]).to_frame("upper")
        elif key == "vix":
            data = raw.CLOSE.to_frame("vix")
            if (data.vix <= 0).any():
                raise ValueError("Invalid VIX")
        else:
            data = raw[[key]].dropna()
    data = data.sort_index()
    if (not isinstance(data.index, pd.DatetimeIndex) or data.index.has_duplicates
            or data.index.hasnans or not np.isfinite(data.values).all() or data.empty):
        raise ValueError("Invalid macro data " + key)
    return data


def build(root=ROOT, refresh=False):
    raw = root / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    meta = []
    with TemporaryDirectory(dir=root) as wd:
        db = Path(wd) / "macro.sqlite3"
        conn = sqlite3.connect(db)
        try:
            for key, url in SOURCES.items():
                path = raw / (key + (".zip" if key == "ff5" else ".csv"))
                if refresh or not path.exists():
                    if key == "effr":
                        url = url.split("&endDate=")[0] + "&endDate=" + str(pd.Timestamp.now().date())
                    blob = get_bytes(url)
                    parse(key, blob)
                    tmp = Path(wd) / path.name
                    tmp.write_bytes(blob)
                    tmp.replace(path)
                    path.with_suffix(".url").write_text(url)
                blob = path.read_bytes()
                src = path.with_suffix(".url")
                values = parse(key, blob)
                lag = 75 if key == "ff5" else 5
                values["available"] = values.index + pd.Timedelta(days=lag)
                values.to_sql(key, conn, index_label="observed")
                conn.execute(f'CREATE UNIQUE INDEX idx_{key} ON "{key}"(available)')
                if key == "effr":
                    events = values.assign(change=values.upper.diff()).dropna()
                    events[events.change != 0].to_sql("policy_events", conn, index_label="observed")
                meta.append(dict(source=key, url=src.read_text() if src.exists() else url,
                                 rows=len(values), through=str(values.index[-1].date()),
                                 lag_days=lag, sha256=hashlib.sha256(blob).hexdigest()))
            pd.DataFrame(meta).to_sql("sources", conn, index=False)
            if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("Invalid macro DB")
        finally:
            conn.close()
        os.replace(db, root / db.name)
    return meta


def asof(data, dates, tolerance):
    if data.index.has_duplicates or not data.index.is_monotonic_increasing:
        raise ValueError("Expected unique sorted availability dates")
    aligned = data.reindex(dates, method="ffill", tolerance=pd.Timedelta(days=tolerance))
    if not np.isfinite(aligned.values).all():
        raise ValueError(f"Missing or stale macro inputs: {list(data)} at {aligned[aligned.isna().any(axis=1)].index[0]}")
    return aligned


def features(dates, root=ROOT):
    dates = pd.DatetimeIndex(dates)
    with sqlite3.connect((root / "macro.sqlite3").as_uri() + "?mode=ro", uri=True) as conn:
        tables = {k: pd.read_sql(f'SELECT * FROM "{k}" ORDER BY available', conn,
                                 parse_dates=["available"], index_col="available").drop(columns="observed")
                  for k in SOURCES}
    rates = tables["DGS2"].join(tables["DGS10"], how="inner")
    rates["slope"] = rates.DGS10 - rates.DGS2
    rates["shock"] = rates.DGS2.diff(21)
    policy = tables["effr"].upper.diff(63).to_frame("policy")
    styles = tables["ff5"].rolling(3).sum()
    return pd.concat([asof(tables["vix"], dates, 7),
                      asof(rates[["slope", "shock"]], dates, 7),
                      asof(policy, dates, 7), asof(styles, dates, 40)], axis=1)
