"""HK-Matrix-F1 scores and independent mark-to-mark settlement quotes.

The 2026 research release, financial seed and historical constituents are read-only.
No ranking, sample, order or account writes are performed here.
"""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3

import numpy as np
import pandas as pd

from . import data, models
from . import live_sources as src
from scripts.next_hk_quality import valuations

WEIGHTS = "d85fab7992d377d6fe69f227c2ccc8f540283af1e7333fd9e71a258cc2385053"
MEMBERS = "f39f78fd93191bd490418031b7a10d710368bc9aaf21bdbbcffede5da956469c"
REVIEW = "8d726fa50e4e739f0920107355cc55a70fee00ebac5bcbcb69cbeebd459aa736"
WIDE = "research/factor_lab/validation/hk_expanded"
RULE = "defense+liquidity+fundamental"


def _weights(root):
    db = (root / data.FOLDER / "20261226.sqlite3").resolve()
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro", uri=True)) as conn:
        rows = conn.execute("""SELECT feature, ic FROM coefficients
            WHERE year=2026 AND h=20 AND scope='context' ORDER BY feature""").fetchall()
    if sha256(json.dumps(rows).encode()).hexdigest() != WEIGHTS:
        raise ValueError("Unexpected 2026 IC weights")
    return dict(rows)


def _extend(table, cache, target):
    """Import pinned HSI Appendix 1 notices without changing the frozen roster."""
    from scripts.hsi_members import parse_pdf, URL

    manifest = cache / "hsi_reviews.json"
    if not manifest.exists():
        raise ValueError("HSI membership expired, missing quarterly notices")
    for item in json.loads(manifest.read_bytes()):
        stamp, digest = item["stamp"], item["sha256"]
        if not re.fullmatch(r"\d{8}T\d{6}", stamp):
            raise ValueError("Invalid HSI release")
        file = cache / "hsi" / (stamp+".pdf")
        raw = file.read_bytes() if file.exists() else src.get(URL.format(stamp))
        if sha256(raw).hexdigest() != digest:
            raise ValueError("Unverified HSI Appendix 1")
        date, before, after = parse_pdf(raw)
        last = pd.Period(table.index[-1], freq="M")
        if (pd.Period(date, freq="M") != last or stamp[:8] >= date.replace("-", "")
                or set(table.columns[table.iloc[-1].eq(1)]) != before):
            raise ValueError("Discontinuous HSI review")
        src.save(file, raw)
        for name in sorted(after-set(table.columns)):
            table[name] = 0
        for month in range(1, 4):
            table.loc[str(last+month)] = table.columns.isin(after).astype(int)
        if target in table.index:
            return


def _members(wide, dates, cache=None):
    path = wide / "members.csv"
    if data.digest(path) != MEMBERS:
        raise ValueError("Historical HK membership changed")
    table = pd.read_csv(path, index_col=0)
    if dates[-1] > pd.Timestamp("2026-12-31"):
        # The 7 December 2026 quarterly review retained the September roster.
        # Check its source hash, additions and removals before extending to Q1.
        audit = json.loads((wide.parent/"hk_members_audit.json").read_bytes())
        row = next(r for r in audit["sources"] if r["effective"] == "2026-12-07")
        if (data.digest(wide.parent / "hsi/h20261120.pdf") != REVIEW
                or row["sha256"] != REVIEW or row["added"] or row["deleted"]
                or row["count"] != table.loc["2026-12"].sum()):
            raise ValueError("Unverified December HSI review")
        for month in ("2027-01", "2027-02", "2027-03"):
            table.loc[month] = table.loc["2026-12"]
        if dates[-1].strftime("%Y-%m") not in table.index and cache is not None:
            _extend(table, cache, dates[-1].strftime("%Y-%m"))
    membership = table.reindex(dates.strftime("%Y-%m")).set_axis(dates)
    if not membership.isin([0, 1]).all().all() or membership.sum(axis=1).min() < 55:
        raise ValueError("HSI membership expired or incomplete")
    return membership.eq(1)


def _pb(symbol, day, cache):
    # Keep the valuation history separate from the immutable training seed.
    path = cache.parent / "pb" / str(day.to_period("M")) / f"{symbol}.json"
    if not path.exists():
        params = dict(openapi=1, dspName="iphone", tn="tangram", client="app",
                      query="市净率", code=symbol[:4].zfill(5), word="", resource_id="51171",
                      market="hk", tag="市净率", chart_select="全部", industry_select="",
                      skip_industry=1, finClientType="pc")
        payload = json.loads(src.get("https://finance.baidu.com/opendata", params))
        result = payload["Result"][0]["DisplayData"]["resultData"]["tplData"]["result"]
        rows = pd.DataFrame(result["chartInfo"][0]["body"]).dropna()
        pairs = [[str(d), float(v)] for d, v in rows.values]
        if not pairs or pd.Timestamp(max(p[0] for p in pairs)) < day - pd.Timedelta(days=35):
            raise ValueError(f"Stale valuation history for {symbol}")
        src.save(path, json.dumps(pairs, allow_nan=False).encode())
    return valuations(json.loads(path.read_bytes()), pd.DatetimeIndex([day]), lag=31).iloc[0]


def _financials(wide, cache, day, symbols):
    path = cache / "financials.parquet"
    if not path.exists():
        frame = data.financials(wide, pd.DatetimeIndex([day]), symbols)
        values = pd.DataFrame({name: x.iloc[0] for name, x in frame.items()})
        if day >= pd.Timestamp("2027-01-15"):
            # Update each month as the 31-day lag moves beyond the seed.
            wanted = [s for s in symbols if (wide / "pb" / f"{s}.json").exists()]
            with src.ThreadPoolExecutor(3) as pool:
                values.loc[wanted, "cheap"] = list(pool.map(lambda t: _pb(t, day, cache), wanted))
        if values.cheap.count() < len(symbols)*.8 or values.roe.count() < len(symbols)*.5:
            raise ValueError("Insufficient current financial coverage")
        src.save(path, values.to_parquet())
    values = pd.read_parquet(path).loc[symbols]
    return {name: values[name].to_frame(day).T for name in values}


def _features(o, c, hi, lo, vol, index, members, raw, fund):
    """Last-row equivalent of the frozen panel, without rewriting its date cutoff."""
    amt = c * vol
    ok = members & (vol > 0) & c.notna() & (amt.rolling(20).median() >= 5e7) & (c.notna().cumsum() >= 126)
    ret = c.pct_change(fill_method=None)
    rm = index.close.pct_change(fill_method=None)
    beta = ret.rolling(63).cov(rm).div(rm.rolling(63).var(), axis=0)
    resid = ret - beta.shift().mul(rm, axis=0)
    env, context = data.regimes(raw, index, ret, c, members)
    bar = (c-lo)/(hi-lo).replace(0, np.nan)
    intraday = c/o-1
    gain = ret.clip(lower=0)
    fields = {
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
    groups = {k: list(v) for k, v in fields.items()}
    last = ok.tail(1)
    ranked = {key: data.rank(value.tail(1), last).fillna(0).to_numpy(dtype="float32")
              for group in fields.values() for key, value in group.items()}
    return data.Panel(o.tail(1), c.tail(1), index.tail(1), last, ranked, groups,
                      env.tail(1), context.tail(1), pd.DataFrame())


def _score(p, weights):
    groups, rules, mix, matrix, names = models.design(p)
    if set(names) != set(weights):
        raise ValueError("IC inputs do not match the frozen release")
    ic = (matrix[-1] @ np.array([weights[k] for k in names])).astype("float32")
    rule = (mix @ groups[-1].T)[rules.index(RULE)]
    used = p.eligible.iloc[-1]
    if used.sum() < 16 or not np.isfinite([ic[used], rule[used]]).all():
        raise ValueError("Invalid HK score coverage")
    return {s: dict(ic=float(ic[i]), rule=float(rule[i])) for i, s in enumerate(used.index) if used.iloc[i]}


def load(root, day):
    root = Path(root)
    asof = src.date_key(day)
    if pd.Timestamp.now(tz=src.HK).tz_localize(None) < asof+pd.Timedelta(hours=15, minutes=30):
        raise ValueError("Mainland close not yet available")
    weights = _weights(root)
    cache = src.folder(root, day)
    dates = src.xc.get_calendar("XHKG").sessions_in_range(asof-pd.Timedelta(days=500), asof)
    dates = dates.tz_localize(None)[-300:]
    members = _members(root/WIDE, dates, cache.parent)
    symbols = members.columns[members.tail(5).any()].tolist()
    bars = src.quotes(cache, asof, symbols + ["HSI", "CSI"])
    index = bars["HSI"].reindex(dates)
    if index.close.isna().any():
        raise ValueError("Incomplete HSI index data")
    macro = src.macro_frame(root, cache, dates, bars["CSI"])
    fund = _financials(root/WIDE, cache, asof, symbols)
    o, hi, lo, c, v = (pd.DataFrame({k: bars[k][field] for k in symbols}, index=dates)
                        for field in src.COLUMNS)
    if c.iloc[-1].isna().any() or o.iloc[-1].isna().any() or not np.isfinite(macro.tail(64)).all().all():
        raise ValueError("Incomplete current HK panel")
    p = _features(o, c, hi, lo, v, index, members[symbols], macro, fund)
    scores = _score(p, weights)
    meta = dict(weights=WEIGHTS, membership=day[:7], members=int(members.iloc[-1].sum()),
                eligible=len(scores), source="Sina", raw=[s for s in symbols if bars[s].attrs.get("basis")],
                macro=macro.iloc[-1].to_dict(), reported={k: int(x.count(axis=1).iloc[0]) for k, x in fund.items()})
    return dict(day=day, scores=scores, open=o.iloc[-1].to_dict(), close=c.iloc[-1].to_dict(), meta=meta)


def window_prices(root, asof, day, symbols, field):
    """Return both legs at a common adjustment basis, independently of score inputs."""
    end, start = src.date_key(asof), src.date_key(day)
    names = list(symbols)
    if start > end or not names or field not in ("open", "close"):
        raise ValueError("Invalid HK settlement window")
    bars = src.quotes(src.folder(root, asof), end, names)

    def price(frame, when):
        if when not in frame.index or not frame.at[when, "volume"] > 0:
            return None
        x = frame.at[when, field]
        return float(x) if np.isfinite(x) and x > 0 else None

    if any(f.empty or f.index[-1] != end or f.index[0] > start for f in bars.values()):
        raise ValueError("Incomplete HK settlement data")
    result = {k: (price(v, start), price(v, end)) for k, v in bars.items()}
    if len(names) > 1 and any(all(row[i] is None for row in result.values()) for i in (0, 1)):
        raise ValueError("No usable HK settlement prices")
    return result
