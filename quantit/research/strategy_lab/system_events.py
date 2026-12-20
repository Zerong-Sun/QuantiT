"""Dated public events, six-calendar-month windows and cross-market diagnostics."""
from __future__ import annotations

from contextlib import closing
import json
import sqlite3

import numpy as np
import pandas as pd

from quantit.research import equity_data
from . import system_signals as sig

HOUSE = "https://history.house.gov/Institution/Presidents-Coinciding/Party-Government/"
SENATE = "https://www.senate.gov/about/parties-leadership/majority-minority-leaders.htm"
ELECTION = "https://www.fec.gov/introduction-campaign-finance/election-results-and-voting-information/"
PRESIDENT = "https://www.archives.gov/news/topics/presidential-elections"
EXXON = "https://corporate.exxonmobil.com/news/news-releases/"
CHEVRON = "https://www.chevron.com/newsroom/"
# (public event date, implementation or planning horizon if known, family, title, source).
# Retrospectively curated examples must not leak into fitted features.
CASES = [
    ("2017-12-22", "分项实施", "美国政策", "美国税改法签署", "https://www.govinfo.gov/app/details/PLAW-115publ97"),
    ("2021-03-11", "分项实施", "美国政策", "美国救援计划法签署", "https://www.govinfo.gov/app/details/PLAW-117publ2"),
    ("2022-08-16", "分项实施", "美国政策", "通胀削减法签署", "https://www.govinfo.gov/app/details/PLAW-117publ169"),
    ("2024-05-14", "分项实施", "中美政策", "美国公布对华 301 关税复审措施", "https://ustr.gov/about-us/policy-offices/press-office/press-releases/2024/may/us-trade-representative-katherine-tai-take-further-action-china-tariffs-after-releasing-statutory"),
    ("2025-04-02", "2025-04-05 起分批", "美国政策", "对等关税行政令公布", "https://www.whitehouse.gov/presidential-actions/2025/04/regulating-imports-with-a-reciprocal-tariff-to-rectify-trade-practices-that-contribute-to-large-and-persistent-annual-united-states-goods-trade-deficits/"),
    ("2019-09-14", "当日", "中东", "沙特石油设施遇袭", "https://www.eia.gov/TODAYinENERGY/detail.php?id=41413"),
    ("2023-10-07", "当日", "中东", "以色列遭袭，冲突升级", "https://www.eia.gov/TODAYinENERGY/detail.php?id=61142"),
    ("2023-12-15", "当日公告", "海运", "马士基宣布暂停红海通行", "https://www.maersk.com/news/articles/2023/12/15/maersk-operations-through-red-sea-gulf-of-aden"),
    ("2025-06-13", "当日", "中东", "以色列打击伊朗", "https://www.eia.gov/todayinenergy/detail.php?id=65884"),
    ("2026-02-28", "当日", "中东", "霍尔木兹通航严重受阻", "https://www.eia.gov/outlooks/steo/archives/jul26.pdf"),
    ("2024-09-05", "延至 2024 年 11 月底", "产油国", "八个产油国延长自愿减产", "https://www.opec.org/pr-detail/17-05-sep-2024.html"),
    ("2022-12-07", "2023", "油企规划", "雪佛龙有机资本支出预算 140 亿美元", CHEVRON+"2022/q4/chevron-announces-2023-capital-expenditure-budgets"),
    ("2023-12-06", "2024", "油企规划", "雪佛龙有机资本支出预算 155 至 165 亿美元", CHEVRON+"2023/q4/chevron-announces-2024-capex-budget"),
    ("2024-12-05", "2025", "油企规划", "雪佛龙有机资本支出预算 145 至 155 亿美元", CHEVRON+"2024/q4/chevron-announces-2025-capex-budget"),
    ("2025-12-03", "2026", "油企规划", "雪佛龙有机资本支出预算 180 至 190 亿美元", CHEVRON+"2025/q4/chevron-announces-2026-capex-budget-of-18-to-19-billion"),
    ("2022-12-08", "至 2027", "油企规划", "埃克森美孚公布增长及投资计划", EXXON+"2022/1208_exxonmobil-announces-corporate-plan-to-double-earnings-and-cashflow-potential-by-2027"),
    ("2023-12-06", "至 2027", "油企规划", "埃克森美孚更新公司计划", EXXON+"2023/1206_exxonmobil-corporate-plan"),
    ("2024-12-11", "至 2030", "油企规划", "埃克森美孚上游目标每日 540 万桶油当量", EXXON+"2024/1211_exxonmobil-announces-plans-to-2030-that-build-on-its-unique-advantages"),
    ("2025-12-09", "至 2030", "油企规划", "埃克森美孚上调 2030 年计划", EXXON+"2025/1209-exxonmobil-raises-2030-plan-transformation"),
]


def politics():
    """Control at the start of each Congress since 1959. Do not backdate Georgia."""
    rows = []
    for year in range(1959, 2026, 2):
        house = "D" if year <= 1993 or year in (2007, 2009, 2019, 2021) else "R"
        senate = "D" if (year <= 1979 or 1987 <= year <= 1993 or 2007 <= year <= 2013
                         or year in (2021, 2023)) else "R"
        # For the 2001 split, Republicans held the House regardless of the Senate tie.
        if year == 2001:
            senate = "D/R"
        control = house if house == senate else "split"
        date = f"{year}-01-20" if year == 2021 else f"{year}-01-03"
        is_new = bool(rows and control in ("D", "R") and rows[-1]["control"] != control)
        rows.append(dict(date=date, house=house, senate=senate, control=control,
                         gained=is_new, bothFlipped=bool(is_new and rows[-1]["control"] in ("D", "R")),
                         source=HOUSE, session=(year-1789)//2+1))
    return rows


def election_day(year):
    first = pd.Timestamp(year=year, month=11, day=1)
    return first+pd.Timedelta(days=(7-first.weekday()) % 7+1)


def six_months(index, date):
    """Strictly pre-event returns vs the next six calendar months after the event close."""
    date = pd.Timestamp(date)
    ret = index.pct_change(fill_method=None)
    before = ret[(ret.index >= date-pd.DateOffset(months=6)) & (ret.index < date)]
    after = ret[(ret.index > date) & (ret.index <= date+pd.DateOffset(months=6))]
    # During the 1968 paperwork crisis US exchanges closed an extra day a week.
    # Preserve calendar windows and actual sessions, never insert zero returns.
    minimum = 100 if (before.index.year == 1968).any() else 110
    if (min(len(before), len(after)) < minimum or not np.isfinite(pd.concat([before, after])).all()
            or max(part.index.to_series().diff().max().days for part in [before, after]) > 8):
        raise ValueError("Incomplete event window")
    return dict(before=float(before.std()*np.sqrt(252)), after=float(after.std()*np.sqrt(252)),
                change=float((1+after).prod()-1), start=str(after.index[0].date()),
                end=str(after.index[-1].date()), n=len(after), beforeN=len(before))


def political_windows(index):
    rows = []
    for c in politics():
        tag = c["control"] if c["gained"] else "other"
        rows.append(dict(**c, kind="congress", cohort=tag, **six_months(index, c["date"])))
    for year in range(1960, 2025, 4):
        day = str(election_day(year).date())
        rows.append(dict(date=day, kind="election", cohort="election", source=ELECTION, **six_months(index, day)))
    for year in [1961, 1969, 1977, 1981, 1993, 2001, 2009, 2017, 2021, 2025]:
        day = f"{year}-01-20"
        tag = "toD" if year in (1961, 1977, 1993, 2009, 2021) else "toR"
        rows.append(dict(date=day, kind="inauguration", cohort=tag, source=PRESIDENT, **six_months(index, day)))
    groups = {}
    for tag in ("D", "R", "other", "election", "toD", "toR"):
        subset = [r for r in rows if r["cohort"] == tag]
        groups[tag] = dict(count=len(subset), up=sum(r["after"] > r["before"] for r in subset),
                           **{k: float(np.median([r[k] for r in subset])) for k in ("before", "after", "change")},
                           difference=float(np.median([r["after"]-r["before"] for r in subset])))
    return dict(rows=rows, groups=groups)


def levels(root):
    raw = root/"round5/raw"
    equity = equity_data._yahoo((raw/"GSPC").read_bytes(), "^GSPC").close.loc[:sig.END]
    oil = equity_data._yahoo((raw/"CL=F").read_bytes(), "CL=F").close.dropna().loc[:sig.END]
    with closing(sqlite3.connect((root/"futures.sqlite3").as_uri()+"?mode=ro", uri=True)) as db:
        vx = pd.read_sql("SELECT date,settle,exit_settle,ret FROM curve ORDER BY date", db,
                         parse_dates=["date"], index_col="date").loc[:sig.END]
    # Same contract from prior settlement to today's exit. A new front is never spliced as P&L.
    delta = vx.exit_settle-vx.settle.shift()
    np.testing.assert_allclose(delta.iloc[1:], (vx.ret*vx.settle.shift()).iloc[1:], atol=1e-10)
    return {"sp": equity, "vx": delta.fillna(0).cumsum(), "oil": oil}


def move(series, day, relative):
    stamp = pd.Timestamp(day)
    i = series.index.searchsorted(stamp, side="right")
    if not i or i+5 >= len(series) or (series.index[i]-stamp).days > 7:
        return None
    segment = series.iloc[i:i+6]
    if len(segment) != 6 or not np.isfinite(segment).all() or (segment.index[-1]-segment.index[0]).days > 12:
        return None
    step = segment.iloc[-1]/segment.iloc[0]-1 if relative else segment.iloc[-1]-segment.iloc[0]
    return dict(value=float(step), entry=str(segment.index[0].date()), exit=str(segment.index[-1].date()))


def calendar_cases(prices):
    cases = list(CASES)
    for r in politics():
        if r["date"] >= "2007":
            name = {"D": "民主党控制两院", "R": "共和党控制两院", "split": "两院分属不同党派"}[r["control"]]
            cases.append((r["date"], "控制权生效", "国会", name, HOUSE))
    for year in range(2008, 2027, 2):
        cases.append((str(election_day(year).date()), "投票日", "选举",
                      "美国总统大选" if year % 4 == 0 else "美国中期选举", ELECTION))
    for year in [2009, 2017, 2021, 2025]:
        cases.append((f"{year}-01-20", "就任日", "换届",
                     "民主党总统接任" if year in [2009, 2021] else "共和党总统接任", PRESIDENT))
    return [dict(date=d, effective=e, category=c, title=name, source=url,
                 **{k: move(series, d, k == "sp") for k, series in prices.items()})
            for d, e, c, name, url in sorted(cases)]


def macro_inputs(root, days):
    raw = root/"round5/raw"
    pmi_data = json.loads((raw/"cn_pmi.json").read_bytes())
    pmi = pd.DataFrame(pmi_data["observations"])
    pmi.index = pd.to_datetime(pmi.date)
    geo = pd.read_excel(raw/"gpr", engine="xlrd", usecols=["DAY", "GPRD"])
    geo.index = pd.to_datetime(geo.DAY.astype(str), format="%Y%m%d")
    fx = equity_data._yahoo((raw/"FXI").read_bytes(), "FXI").close
    channels = {}
    ports = []
    for code, key in [(6, "hormuz"), (4, "mandeb"), (1, "suez")]:
        packet = json.loads((raw/f"chokepoint{code}").read_bytes())
        data = pd.DataFrame([item["attributes"] for item in packet["features"]])
        data.index = pd.to_datetime(data.date)
        if (packet.get("exceededTransferLimit") or not data.portid.eq(f"chokepoint{code}").all()
                or not data.index.equals(pd.date_range(data.index.min(), data.index.max()))
                or not data.n_tanker.between(0, data.n_total).all()):
            raise ValueError("Inconsistent shipping observations")
        ports.append(data)
        # Stabilize in case of prolonged zero crossings. True zeros must be retained.
        calls = data.n_tanker
        ratio = (calls.rolling(14).sum()+1)/(calls.shift(14).rolling(56).sum()/4+1)-1
        channels[key] = ratio.dropna()
    factors = pd.DataFrame(index=days)
    for key, series, lag, stale in [
        ("pmi", pmi.value-50, 15, 52), ("china", fx.pct_change(20).dropna(), 0, 6),
        ("geo", geo.GPRD.rolling(14).mean().dropna(), 14, 22),
        *((k, v, 14, 22) for k, v in channels.items()),
    ]:
        joined = sig.asof(series, days, lag, stale)
        if key in channels:
            joined.loc[joined.index < "2023-11-15"] = np.nan
        factors[key] = joined.value
        factors[key+"Date"] = joined.observed
    return factors, pd.concat(ports, ignore_index=True)


def improvement_interval(q):
    """Brier loss saved. Resample aligned observations with a 21-session moving block."""
    diff = ((q.base-q.observed).pow(2)-(q.added-q.observed).pow(2)).to_numpy()
    n = len(q)
    starts = np.random.default_rng(42).integers(n, size=(3000, (n+20)//21))
    ix = ((starts[:, :, None]+np.arange(21)) % n).reshape(3000, -1)[:, :n]
    return np.quantile(diff[ix].mean(axis=1), [.025, .975]).tolist()


def incremental(prices, factors):
    """Same dates, same matured labels and the same learners on both sides of every comparison."""
    summary, logs = [], []
    for name, series in prices.items():
        daily = series.pct_change(fill_method=None) if name == "sp" else series.diff()
        local = pd.DataFrame(dict(move=daily.rolling(5).sum(), scale=daily.rolling(20).std(),
                                  longScale=daily.rolling(63).std())).loc["2014":]
        y = series.shift(-6)/series.shift(-1)-1 if name == "sp" else series.shift(-6)-series.shift(-1)
        cutoff = {"sp": .02, "vx": 2., "oil": 3.}[name]
        labels = y.abs().ge(cutoff).astype(float).where(y.notna()).reindex(local.index)
        last = series.index.to_series().shift(-6).reindex(local.index)
        for tag, extras, first in [("macro", ["pmi", "china", "geo"], "2020-01-01"),
                                    ("shipping", ["hormuz", "mandeb", "suez"], "2025-01-01")]:
            controls = [] if tag == "macro" else ["pmi", "china", "geo"]
            frame = local.join(factors[controls+extras]).dropna()
            ye, end = labels.loc[frame.index], last.loc[frame.index]
            baseline, _ = sig.train_years(frame[list(local)+controls], ye, end, first)
            expanded, folds = sig.train_years(frame, ye, end, first)
            use = baseline.notna() & expanded.notna() & ye.notna() & end.notna()
            audit = pd.DataFrame(dict(observed=ye, maturity=end, base=baseline, added=expanded)).loc[use]
            audit["market"], audit["family"] = name, tag
            logs.append(audit)
            for stage, start, stop in [("validation", "2020-01-01", "2023-12-31"), ("test", "2024-01-01", sig.END)]:
                q = audit[(audit.index >= start) & (audit.maturity <= stop)]
                if q.empty:
                    continue
                summary.append(dict(market=name, family=tag, stage=stage, n=len(q), interval=improvement_interval(q), start=str(q.index[0].date()),
                                    end=str(q.index[-1].date()), positives=int(q.observed.sum()),
                                    base=float((q.base-q.observed).pow(2).mean()),
                                    added=float((q.added-q.observed).pow(2).mean()),
                                    folds=[{k: f[k] for k in ("year", "rows", "last")} for f in folds]))
    return summary, pd.concat(logs).rename_axis("date").reset_index()


def context_before(factors, day):
    """Latest prior research date. Never use the event day's inputs or later revisions as a timestamp."""
    loc = factors.index.searchsorted(pd.Timestamp(day), side="left") - 1
    if loc < 0:
        return None
    record = factors.iloc[loc]
    out = {"asof": str(factors.index[loc].date())}
    for key in ["pmi", "china", "geo", "hormuz", "mandeb", "suez"]:
        val = record[key]
        out[key] = None if pd.isna(val) else float(val + (50 if key == "pmi" else 0))
        out[key+"Date"] = None if pd.isna(val) else str(record[key+"Date"].date())
    return out


def analyze(root):
    series = levels(root)
    days = series["sp"].loc["2014":].index.union(series["vx"].index).union(series["oil"].loc["2014":].index)
    factors, ships = macro_inputs(root, days)
    incremental_scores, log = incremental(series, factors)
    cases = calendar_cases(series)
    for event in cases:
        event["context"] = context_before(factors, event["date"])
    return (dict(politics=political_windows(series["sp"]), cases=cases,
                 tests=incremental_scores), factors, ships, log)
