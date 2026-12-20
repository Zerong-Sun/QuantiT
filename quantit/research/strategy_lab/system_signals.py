"""Expanding, maturity-purged classifiers for drawdown and conditional recovery."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import re
import zipfile

import numpy as np
import pandas as pd
from sklearn.ensemble import ExtraTreesClassifier
from sklearn.metrics import roc_auc_score

from quantit.research import equity_data

SECTORS = "XLB XLE XLF XLI XLK XLP XLU XLV XLY".split()
BASE = "ret5 ret20 trend10 trend200 loss63 vol20".split()
EXTRA = "breadth breadthDelta spread spreadDelta impact impactRatio stockBond stockEnergy".split()
PLAN = Path(__file__).resolve().parents[3]/"research/SYSTEM_RISK_PLAN.md"
END = "2026-12-01"
PARAMS = dict(n_estimators=96, min_samples_leaf=24, max_features=.75, random_state=42, n_jobs=1)
LINKS = {
    "cp": "https://www.federalreserve.gov/datadownload/Output.aspx?rel=CP&filetype=zip",
    "gpr": "https://www.matteoiacoviello.com/gpr_files/data_gpr_daily_recent.xls",
    "cn_pmi.json": "https://datacenter-web.eastmoney.com/api/data/v1/get",
}
for key in ["SPY", "TLT", *SECTORS, "FXI", "CL=F", "GSPC"]:
    years = 80 if key == "GSPC" else 20 if key in ("FXI", "CL=F") else 30
    symbol = "%5EGSPC" if key == "GSPC" else key
    LINKS[key+"30" if years == 30 else key] = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1d&range={years}y")
for i in [1, 4, 6]:
    LINKS[f"chokepoint{i}"] = (
        "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/"
        f"Daily_Chokepoints_Data/FeatureServer/0/query?where=portid%3D%27chokepoint{i}%27"
        "&outFields=date,portid,portname,n_tanker,n_total,capacity_tanker&orderByFields=date"
        "&returnGeometry=false&resultRecordCount=10000&f=json")


def register(root, create=False):
    folder = root/"round5"
    lock = folder/"registration.json"
    if create and not lock.exists():
        import requests
        raw = folder/"raw"
        raw.mkdir(exist_ok=True, parents=True)
        for key, url in LINKS.items():
            file = raw/key
            if file.exists():
                continue
            if key == "cn_pmi.json":
                body = (root.parent/"observatory/series/cn_pmi.json").read_bytes()
            else:
                response = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=60)
                response.raise_for_status()
                body = response.content
            file.write_bytes(body)
    archives = [f"round5/raw/{name}" for name in sorted(LINKS)] + [
        "equity.sqlite3", "futures.sqlite3", "round4/review.sqlite3", "round4/signals/SPY.json",
        "round3/equity/weights.csv.gz", "round3/equity/ledger.csv"]
    sources = {name: sha256((root/name).read_bytes()).hexdigest() for name in archives}
    sources[PLAN.name] = sha256(PLAN.read_bytes()).hexdigest()
    if create and not lock.exists():
        with lock.open("x") as out:
            json.dump(dict(date=pd.Timestamp.now(tz="Asia/Shanghai").isoformat(), sources=sources), out, indent=2)
    if not lock.exists() or json.loads(lock.read_bytes())["sources"] != sources:
        raise ValueError("Changed or unregistered fifth-round study")
    return sources


def calendar():
    import exchange_calendars as xc
    return xc.get_calendar("XNYS", start="2002-01-01", end="2026-12-31").sessions_in_range(
        "2002-08-01", END).tz_localize(None)


def market(raw):
    days = calendar()
    bars = {s: equity_data._yahoo((raw/(s+"30")).read_bytes(), s).reindex(days)
            for s in ["SPY", "TLT", *SECTORS]}
    prices = pd.DataFrame({s: x.close for s, x in bars.items()})
    prices["amount"] = bars["SPY"].amount
    prices["open"] = bars["SPY"].open
    if not np.isfinite(prices).all().all() or (prices <= 0).any().any():
        raise ValueError("Missing ETF session")
    return prices


def credit(raw):
    """Same-tenor rate difference. Never mix asynchronous quote days."""
    with zipfile.ZipFile(raw/"cp") as z:
        data = z.read("CP_data.xml")
    quotes = {}
    for grade, key in [("a2", "RIFSPPNA2P2D30_N.B"), ("aa", "RIFSPPNAAD30_N.B")]:
        block = data.split(f'SERIES_NAME="{key}"'.encode())[1].split(b"</kf:Series>")[0]
        values = re.findall(rb'OBS_STATUS="A" OBS_VALUE="([^"]+)" TIME_PERIOD="([^"]+)"', block)
        quotes[grade] = pd.Series([float(x) for x, _ in values],
                                  index=pd.to_datetime([d.decode() for _, d in values]))
    frame = pd.DataFrame(quotes).dropna().sort_index()
    frame["spread"] = 100*(frame.a2-frame.aa)
    if frame.empty or not frame.index.is_unique or not np.isfinite(frame).all().all():
        raise ValueError("Bad CP rates")
    return frame


def asof(source, days, lag, max_age):
    if (not source.index.is_unique or not source.index.is_monotonic_increasing or source.empty
            or not source.notna().all() or lag < 0):
        raise ValueError("Invalid dated source")
    frame = source.to_frame("value").assign(observed=source.index)
    frame.index += pd.Timedelta(days=lag)
    return frame.reindex(days, method="ffill", tolerance=pd.Timedelta(days=max_age-lag))


def features(prices, spreads):
    spy = prices.SPY
    changes = prices[["SPY", "TLT", *SECTORS]].pct_change(fill_method=None)
    ret = changes.SPY
    breadth = (prices[SECTORS] > prices[SECTORS].rolling(50).mean()).mean(axis=1)
    # Basis points of daily movement per billion USD of turnover, not a bid-ask quote.
    impact = ret.abs()*1e13/prices.amount
    credit_obs = asof(spreads.spread, prices.index, 5, 26)
    spread = credit_obs.value
    table = pd.DataFrame(dict(
        ret5=spy.pct_change(5), ret20=spy.pct_change(20), trend10=spy/spy.rolling(10).mean()-1,
        trend200=spy/spy.rolling(200).mean()-1, loss63=spy/spy.rolling(63).max()-1,
        vol20=np.sqrt(252*ret.pow(2).rolling(20).mean()),
        breadth=breadth, breadthDelta=breadth.diff(10), spread=spread,
        spreadDelta=spread.diff(20), cpDate=credit_obs.observed,
        impact=impact.rolling(5).mean(), impactRatio=impact.rolling(5).mean()/impact.rolling(63).mean(),
        stockBond=ret.rolling(60).corr(changes.TLT), stockEnergy=ret.rolling(60).corr(changes.XLE),
    )).iloc[199:].copy()
    table["pressure"] = (table.loss63 <= -.04) | (table.vol20 >= .20)
    if not np.isfinite(table[BASE+EXTRA]).all().all():
        raise ValueError("Missing risk inputs")
    return table


def outcomes(prices):
    """Next open is the common reference for both labels, never the signal close."""
    labels = pd.DataFrame(index=prices.index)
    for name, n in [("alarm", 10), ("rebound", 20)]:
        worst = prices.SPY.rolling(n).min().shift(-n)/prices.open.shift(-1)-1
        move = prices.SPY.shift(-n)/prices.open.shift(-1)-1
        label = worst <= -.04 if name == "alarm" else ((move > 0) & (worst >= -.05))
        labels[name] = label.astype(float).where(worst.notna() & move.notna())
        labels[name+"End"] = prices.index.to_series().shift(-n)
    return labels


def train_years(x, y, end, first, condition=None):
    """Forecast each year from labels ending strictly before January 1."""
    if not x.index.is_unique or not x.index.is_monotonic_increasing or not x.index.equals(y.index) or not x.index.equals(end.index):
        raise ValueError("Bad training alignment")
    if (end.notna() & (end <= x.index)).any():
        raise ValueError("Label predates signal")
    valid = x.notna().all(axis=1)
    pool = valid & y.notna() & end.notna()
    if condition is not None:
        pool &= condition
    test = x[valid & (x.index >= pd.Timestamp(first))]
    result = pd.Series(index=x.index, dtype=float)
    folds = []
    for year, block in test.groupby(test.index.year):
        eligible = pool & (end < pd.Timestamp(year=year, month=1, day=1))
        sample = y[eligible]
        if len(sample) < 50 or sample.nunique() != 2:
            raise ValueError(f"Insufficient matured training observations for {year}")
        model = ExtraTreesClassifier(**PARAMS).fit(x.loc[eligible], sample)
        result.loc[block.index] = model.predict_proba(block)[:, 1]
        folds.append(dict(year=year, last=end[eligible].max().date().isoformat(),
                          rows=len(sample), positives=int(sample.sum()), first=str(block.index[0].date()),
                          importance=dict(zip(x.columns, model.feature_importances_.tolist()))))
    return result, folds


def size(x, with_recovery):
    ceiling = (1-3.2*(x.alarmP-.10).clip(0, .25)).clip(.2, 1.)
    target = (.16/x.vol20).clip(.10, 1.)
    if with_recovery:
        recover = x.pressure & (x.reboundP >= .60) & (x.alarmP < .15) & (x.trend10 > 0)
        target = target.where(~recover, target.clip(lower=.75))
    return np.minimum(target, ceiling)


def train(prices, spreads):
    x = features(prices, spreads)
    labels = outcomes(prices).loc[x.index]
    folds = {}
    for k in ["alarm", "rebound"]:
        for suffix, columns in [("Base", BASE), ("P", BASE+EXTRA)]:
            name = k+suffix
            x[name], folds[name] = train_years(x[columns], labels[k], labels[k+"End"],
                                              "2007-01-01", x.pressure if k == "rebound" else None)
    x = x.loc["2007":].copy()
    x["alert"] = size(x, False)
    x["restore"] = size(x, True)
    if x.isna().any().any() or not x[["alert", "restore"]].apply(lambda col: col.between(.1, 1).all()).all():
        raise ValueError("Missing or invalid forecast")
    return x, labels.loc[x.index], folds


def scores(x, labels, start, end):
    rows = {}
    for k in ["alarm", "rebound"]:
        ok = (x.index >= start) & (labels[k+"End"] <= end)
        if k == "rebound":
            ok &= x.pressure
        obs = labels.loc[ok, k]
        pred = x.loc[ok, k+"P"]
        base = x.loc[ok, k+"Base"]
        flag = pred >= (.15 if k == "alarm" else .60)
        rows[k] = dict(n=len(obs), positive=int(obs.sum()), alerts=int(flag.sum()),
                       hits=int(obs[flag].sum()), brier=float(((obs-pred)**2).mean()),
                       base=float(((obs-base)**2).mean()),
                       auc=float(roc_auc_score(obs, pred)) if obs.nunique() == 2 else None)
    return rows
