"""Causal alignment for the frozen HK cross-section and monetary indicators."""
from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd
import requests

from scripts.next_hk_quality import dated, valuations

END = "2026-12-11"
FOLDER = "research/hk_matrix"
HKMA = "https://api.hkma.gov.hk/public/market-data-and-statistics/daily-monetary-statistics/daily-figures-interbank-liquidity"
LPR = "https://datacenter-web.eastmoney.com/api/data/v1/get"


def fetch(root):
    """Cache original downloads once. Replaying an archive never requires network."""
    path = root / FOLDER / "rates"
    path.mkdir(exist_ok=True, parents=True)
    for name, url, params in [
        ("hkma", HKMA, {"pagesize": 2400}),
        ("lpr", LPR, dict(reportName="RPTA_WEB_RATE", columns="TRADE_DATE,LPR1Y,LPR5Y",
                          sortColumns="TRADE_DATE", sortTypes="-1", pageSize=120)),
    ]:
        file = path / (name + ".json")
        if file.exists():
            continue
        response = requests.get(url, params=params, timeout=45)
        response.raise_for_status()
        result = response.json()["result"]
        if len(result["records" if name == "hkma" else "data"]) < (1800 if name == "hkma" else 85):
            raise ValueError("incomplete " + name)
        with file.open("xb") as f:
            f.write(response.content)


def lagged(frame, key, days, dates, tolerance):
    """Never use a later row or extrapolate across a long data outage."""
    d = frame.set_index(pd.to_datetime(frame[key]).dt.normalize()).drop(columns=key).sort_index()
    d.index += pd.Timedelta(days=days)
    if not d.index.is_unique:
        raise ValueError(f"duplicate date in {key}")
    return d.reindex(dates, method="ffill", tolerance=pd.Timedelta(days=tolerance))


def indicators(root, dates):
    def read(path):
        return json.loads((root / path).read_bytes())

    hk = pd.DataFrame(read(FOLDER + "/rates/hkma.json")["result"]["records"])
    hk = lagged(hk[["end_of_date", "disc_win_base_rate", "hibor_fixing_1m", "closing_balance"]],
                "end_of_date", 2, dates, 10)
    hk.columns = ["base", "hibor", "balance"]
    cn = pd.DataFrame(read(FOLDER + "/rates/lpr.json")["result"]["data"])
    cn = lagged(cn, "TRADE_DATE", 7, dates, 45)
    parts = [hk, cn]
    for key in ("cn_pmi", "cn_m2"):
        frame = pd.DataFrame(read(f"observatory/series/{key}.json")["observations"])
        parts.append(lagged(frame[["date", "value"]], "date", 45, dates, 50).rename(columns={"value": key}))
    path = root / "strategy-lab/macro.sqlite3"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        for key, name in [("effr", "upper"), ("vix", "vix"), ("DGS10", "DGS10"), ("DGS2", "DGS2")]:
            frame = pd.read_sql(f"SELECT available,{name} FROM {key}", db)
            parts.append(lagged(frame, "available", 0, dates, 12))
    csi = pd.read_parquet(root / "indices_cache/000300.SS_1d.parquet").close
    parts.append(csi.reindex(dates, method="ffill", tolerance=pd.Timedelta(days=12)).rename("csi"))
    raw = pd.concat(parts, axis=1).astype(float)
    # Some HKMA records refer to non-fixing days. Carry the previous fixing only briefly.
    raw = raw.ffill(limit=3)
    missing = raw.loc["2021-01":].isna().sum()
    if missing.any():
        raise ValueError(f"incomplete macro series: {missing[missing > 0].to_dict()}")
    return raw


def regimes(raw, index, ret, close, members):
    ma = close.rolling(20).mean()
    breadth = (close > ma).where(members & ma.notna()).astype(float).mean(axis=1)
    advances = (ret > 0).where(members & ret.notna()).astype(float).mean(axis=1)
    env = raw.assign(hsi=index.close, breadth=breadth, advances5=advances.rolling(5).mean(),
                     dispersion=ret.where(members).std(axis=1), hsi_trend=index.close / index.close.rolling(60).mean() - 1)
    tight = sum(x.astype(int) for x in [env.base.diff(63) > 0, env.hibor.diff(21) > .25,
                                         env.upper.diff(63) > 0, env.cn_pmi < 50])
    weak = sum(x.astype(int) for x in [breadth < .40, env.vix > 25, env.advances5 < .45])
    env["full"] = 1.
    env["trend"] = np.where((env.hsi_trend < 0) & (breadth < .45), .5, 1.)
    env["policy"] = np.where((tight >= 2) & (env.LPR1Y.diff(63) >= 0), .5, 1.)
    env["mood"] = np.where(weak >= 2, .5, 1.)
    # Bounded economic scales, no normalization on the full sample.
    signals = pd.DataFrame(dict(
        base=env.base.diff(63), funding=env.hibor.diff(21),
        liquidity=np.log(env.balance.where(env.balance > 0)).diff(21),
        lpr=env.LPR1Y.diff(63) * 5, mortgage=env.LPR5Y.diff(63) * 5,
        factory=(env.cn_pmi-50)/3, credit=env.cn_m2.diff(63)/2, fed=env.upper.diff(63),
        slope=env.DGS10-env.DGS2, vix=(env.vix-20)/10, csi=env.csi.pct_change(21)*10,
        breadth=(breadth-.5)*2, dispersion=env.dispersion*50-1, advances=(env.advances5-.5)*4,
    )).astype(float).clip(-3, 3).fillna(0)
    return env, signals


@dataclass
class Panel:
    op: pd.DataFrame
    close: pd.DataFrame
    index: pd.DataFrame
    eligible: pd.DataFrame
    factors: dict
    groups: dict
    env: pd.DataFrame
    context: pd.DataFrame
    coverage: pd.DataFrame


def rank(x, ok):
    a = x.replace([np.inf, -np.inf], np.nan).where(ok)
    return a.rank(axis=1).sub((a.count(axis=1)+1)/2, axis=0).div(a.count(axis=1).clip(lower=1), axis=0)


def financials(wide, dates, symbols):
    """Book-to-price availability must not depend on any later annual filing."""
    out = {k: pd.DataFrame(np.nan, index=dates, columns=symbols)
           for k in ("roe", "roa", "cash", "cheap")}
    for symbol in symbols:
        price = wide / "pb" / f"{symbol}.json"
        if price.exists():
            out["cheap"][symbol] = valuations(json.loads(price.read_bytes()), dates, lag=31)
        reports = [wide / k / f"{symbol}.json" for k in ("reports_v2", "reports")]
        file = next((v for v in reports if v.exists()), None)
        facts = wide / "fundamentals" / f"hk_{symbol}.json"
        if file is None or not facts.exists():
            continue
        rows = dated(json.loads(facts.read_bytes())["rows"], json.loads(file.read_bytes()), first_filing=True)
        if rows.empty:
            continue
        data = rows.sort_values("available").set_index("available").reindex(dates, method="ffill")
        fresh = (dates-data.end).dt.days.between(1, 730)
        for key in ("roe", "roa", "cash"):
            out[key][symbol] = pd.to_numeric(data[key], errors="coerce").where(fresh)
    return out


def panel(root):
    wide = root / "research/factor_lab/validation/hk_expanded"
    index = pd.read_parquet(root / "indices_cache/_HSI_1d.parquet").loc["2020":END]
    t = index.index
    mem = pd.read_csv(wide / "members.csv", index_col=0)
    if not t.is_monotonic_increasing or not t.is_unique or t[-1] != pd.Timestamp(END):
        raise ValueError("HSI calendar")
    members = mem.reindex(t.strftime("%Y-%m")).set_axis(t).eq(1)
    if members.loc["2021-04":].sum(axis=1).min() < 55:
        raise ValueError("missing membership")
    files = {k: pd.read_parquet(wide / f"hk_{k}.parquet").reindex(t) for k in mem}
    o, c, hi, lo, vol = (pd.DataFrame({k: v[f] for k, v in files.items()})
                         for f in ["open", "close", "high", "low", "volume"])
    if ((o <= 0) | (c <= 0)).any().any() or not (o.iloc[-1].notna() | ~members.iloc[-1]).all():
        raise ValueError("bad quotes or incomplete last day")
    amt = c * vol
    ok = members & (vol > 0) & c.notna() & (amt.rolling(20).median() >= 5e7) & (
        c.notna().cumsum() >= 126)
    if ok.loc["2021-04":].sum(axis=1).min() < 16:
        raise ValueError("incomplete universe")
    fund = financials(wide, t, mem.columns)
    ret = c.pct_change(fill_method=None)
    rm = index.close.pct_change(fill_method=None)
    beta = ret.rolling(63).cov(rm).div(rm.rolling(63).var(), axis=0)
    resid = ret - beta.shift().mul(rm, axis=0)
    env, context = regimes(indicators(root, t), index, ret, c, members)
    bar = (c-lo)/(hi-lo).replace(0, np.nan)
    intraday = c/o-1
    gain = ret.clip(lower=0)
    raw = {
        "momentum": dict(mom21=c/c.shift(21)-1, mom63=c/c.shift(63)-1,
                         skip126=c.shift(21)/c.shift(126)-1, skip252=c.shift(21)/c.shift(252)-1),
        "reversal": dict(rev1=-ret, rev5=1-c/c.shift(5), z20=(c.rolling(20).mean()-c)/c.rolling(20).std(),
                         rsi14=-gain.rolling(14).sum()/ret.abs().rolling(14).sum()),
        "defense": dict(lowvol=-ret.rolling(21).std(), downside=-ret.clip(upper=0).pow(2).rolling(63).mean(),
                        lowbeta=-beta, maxloss=ret.rolling(21).min(), no_lottery=-ret.rolling(21).max()),
        "liquidity": dict(turnover=amt.rolling(21).mean(), amihud=-(ret.abs()/amt).rolling(21).mean(),
                          stable_vol=-vol.rolling(21).std()/vol.rolling(21).mean(),
                          narrow=-((hi-lo)/c).rolling(21).mean()),
        "path": dict(high252=c/c.rolling(252).max(), persistence=(ret > 0).where(ret.notna()).rolling(63).mean(),
                     efficiency=(c/c.shift(63)-1)/ret.abs().rolling(63).sum(),
                     drawdown=c/c.rolling(63).max(), intraday=intraday.rolling(21).mean()),
        "flow": dict(money=((bar*2-1)*amt).rolling(20).sum()/amt.rolling(20).sum(),
                     pressure=(np.sign(ret)*vol).rolling(10).sum()/vol.rolling(10).sum(),
                     close_loc=bar, relative_volume=vol.rolling(5).mean()/vol.rolling(63).mean(),
                     breakout=(c-hi.shift().rolling(20).max())/c),
        "relative": dict(resid21=resid.rolling(21).sum(), resid63=resid.rolling(63).sum(),
                         residual_risk=-resid.rolling(63).std(),
                         risk_adj=ret.rolling(63).mean()/ret.rolling(63).std()),
        "fundamental": fund,
    }
    factors, groups, records = {}, {}, []
    for name, fields in raw.items():
        groups[name] = list(fields)
        for key, values in fields.items():
            ranked = rank(values, ok)
            records.append(dict(family=name, factor=key, valid=int(ranked.count().sum()),
                                total=int(ok.values.sum())))
            factors[key] = ranked.fillna(0).to_numpy(dtype="float32")
    return Panel(o, c, index, ok, factors, groups, env, context, pd.DataFrame(records))


def digest(file):
    return hashlib.sha256(Path(file).read_bytes()).hexdigest()
