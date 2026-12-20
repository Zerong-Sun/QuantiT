"""Annual financial research. No estimates of missing announcement dates."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

# id, label, unit, definition, CN, US, HK. Only combine fields in comparable units.
FIELDS = [
    (
        "roe",
        "净资产收益率",
        "%",
        "归母利润与权益之比，A 股取加权口径，美港取平均权益口径",
        "ROEJQ",
        "ROE_AVG",
        "ROE_AVG",
    ),
    ("roa", "总资产收益率", "%", "年报资产收益率，按各市场供应商口径", "ZZCJLL", "ROA", "ROA"),
    ("roic", "投入资本回报率", "%", "税后经营收益相对投入资本", "ROIC", "", "ROIC_YEARLY"),
    ("gross", "销售毛利率", "%", "毛利 ÷ 营业收入", "XSMLL", "GROSS_PROFIT_RATIO", "GROSS_PROFIT_RATIO"),
    ("net", "销售净利率", "%", "净利润 ÷ 营业收入", "XSJLL", "NET_PROFIT_RATIO", "NET_PROFIT_RATIO"),
    (
        "sales_yoy",
        "营收同比",
        "%",
        "年营业收入同比增速",
        "TOTALOPERATEREVETZ",
        "OPERATE_INCOME_YOY",
        "OPERATE_INCOME_YOY",
    ),
    (
        "profit_yoy",
        "归母利润同比",
        "%",
        "归母净利润同比增速",
        "PARENTNETPROFITTZ",
        "PARENT_HOLDER_NETPROFIT_YOY",
        "HOLDER_PROFIT_YOY",
    ),
    ("core_yoy", "扣非利润同比", "%", "扣除非经常性损益后的归母利润同比", "KCFJCXSYJLRTZ", "", ""),
    ("core_roe", "扣非净资产收益率", "%", "年报扣非加权净资产收益率", "ROEKCJQ", "", ""),
    ("debt", "资产负债率", "%", "负债合计 ÷ 资产合计", "ZCFZL", "DEBT_ASSET_RATIO", "DEBT_ASSET_RATIO"),
    ("current", "流动比率", "倍", "流动资产 ÷ 流动负债", "LD", "CURRENT_RATIO", "CURRENT_RATIO"),
    ("quick", "速动比率", "倍", "速动资产 ÷ 流动负债", "SD", "SPEED_RATIO", ""),
    ("turnover", "总资产周转率", "次", "年营业收入 ÷ 平均总资产", "TOAZZL", "TOTAL_ASSETS_TR", ""),
    ("inventory", "存货周转天数", "天", "年报披露的存货平均周转天数", "CHZZTS", "INVENTORY_TDAYS", ""),
    (
        "receivable",
        "应收账款周转天数",
        "天",
        "年报披露的应收账款平均周转天数",
        "YSZKZZTS",
        "ACCOUNTS_RECE_TDAYS",
        "",
    ),
    ("cash_margin", "经营现金流率", "%", "经营现金净流量 ÷ 营业收入", "JYXJLYYSR", "", "OCF_SALES"),
    ("interest_cover", "利息保障倍数", "倍", "息税前利润 ÷ 利息支出", "INTEREST_COVERAGE_RATIO", "", ""),
    ("bad_loans", "银行不良率", "%", "不良贷款 ÷ 贷款余额", "NONPERLOAN", "", ""),
    ("provision", "银行拨备覆盖率", "%", "贷款减值准备 ÷ 不良贷款", "BLDKBBL", "", ""),
    ("capital", "核心一级资本充足率", "%", "核心一级资本净额 ÷ 风险加权资产", "HXYJBCZL", "", ""),
]
LOW = {"debt", "inventory", "receivable", "bad_loans"}
CHANGE = {
    "roe",
    "roa",
    "gross",
    "net",
    "debt",
    "current",
    "quick",
    "turnover",
    "cash_margin",
    "inventory",
    "receivable",
    "sales_yoy",
    "profit_yoy",
    "roic",
}
MARKETS = ("cn", "us", "hk")
EXTRAS = [
    ("cash_gap", "现金与利润率差", "百分点", "经营现金流率 − 销售净利率"),
    ("profit_spread", "利润与营收增速差", "百分点", "归母利润同比 − 营收同比"),
    ("margin_gap", "毛利至净利落差", "百分点", "销售毛利率 − 销售净利率"),
]


def definitions():
    for key, name, unit, desc, *_ in FIELDS:
        yield key, name, unit, desc
        if key in CHANGE:
            yield key + "_delta", name + "年变化", (
                "百分点" if unit == "%" else unit
            ), name + " − 上一连续财年同指标"
    yield from EXTRAS


def annual(rows, venue):
    f = pd.DataFrame(rows)
    if f.empty or "REPORT_DATE" not in f:
        return pd.DataFrame()
    f["period"] = pd.to_datetime(f.REPORT_DATE, errors="coerce")
    if venue == "cn":
        f = f.loc[f.period.dt.strftime("%m-%d").eq("12-31")].copy()
    elif "DATE_TYPE_CODE" not in f:
        return pd.DataFrame()
    else:
        f = f.loc[f.DATE_TYPE_CODE.eq("001")].copy()
    if venue == "hk":
        # This feed lacks publication timestamps. Fiscal observations only.
        f["available"] = f.period
    else:
        notice = pd.to_datetime(
            f.get("NOTICE_DATE", pd.Series(index=f.index, dtype="object")), errors="coerce"
        )
        update = pd.to_datetime(
            f.get("UPDATE_DATE", pd.Series(index=f.index, dtype="object")), errors="coerce"
        )
        f["available"] = pd.concat([notice, update], axis=1).max(axis=1) + pd.Timedelta(days=1)
        f = f.loc[notice.ge(f.period)].copy()
    f = f.dropna(subset=["period", "available"]).sort_values(["period", "available"])
    # Avoid mixing multiple revisions of the same annual period.
    f = f.drop_duplicates("period", keep="last")
    values = f[["period", "available"]].copy()
    for key, _, _, _, *names in FIELDS:
        field = names[MARKETS.index(venue)]
        values[key] = pd.to_numeric(f[field], errors="coerce") if field and field in f else np.nan
    if venue == "cn":
        values["cash_margin"] *= 100
    values["cash_gap"] = values.cash_margin - values.net
    values["margin_gap"] = values.gross - values.net
    values["profit_spread"] = values.profit_yoy - values.sales_yoy
    adjacent = f.period.diff().dt.days.between(330, 400) & f.available.ge(f.available.shift())
    for key in sorted(CHANGE):
        values[key + "_delta"] = values[key].diff().where(adjacent)
    return values.replace([np.inf, -np.inf], np.nan)


def align(reports, dates):
    """Search known rows by period, including cases of late updates to old reports."""
    if reports.empty:
        return pd.DataFrame(index=dates)
    events = reports.sort_values(["available", "period"]).copy()
    events = events.loc[events.period.eq(events.period.cummax())].drop_duplicates(
        "available", keep="last"
    )
    known = events.set_index("available").reindex(dates, method="ffill")
    fresh = (dates - known.period).dt.days.between(0, 730)
    return known.drop(columns="period").where(fresh)


def read_inputs(root, venue, cn_root):
    raw, prices, metadata = {}, {}, {}
    if venue == "cn":
        pointer = cn_root / "current.json"
        if not pointer.exists():
            return {}, {}, {}
        manifest = json.loads(pointer.read_text())
        base = cn_root / "snapshots" / manifest["snapshot"]
        paths = {s: base / "sources" / f"{s}-financial.json" for s in manifest["symbols"]}
    else:
        paths = {p.stem[3:]: p for p in sorted((root / "fundamentals").glob(venue + "_*.json"))}
    for symbol, path in paths.items():
        if not path.is_file():
            continue
        content = path.read_bytes()
        doc = json.loads(content)
        if venue == "cn":
            rows = doc["result"]["data"]
            panel = pd.read_parquet(
                base / "panels" / f"{symbol}.parquet", columns=["open", "signal_close", "close"]
            )
            prices[symbol] = panel.open * panel.signal_close / panel.close.where(panel.close > 0)
        else:
            if doc["symbol"] != symbol or doc["venue"] != venue:
                raise ValueError(f"Unexpected issuer {path.name}")
            rows = doc["rows"]
            if venue == "us":
                from quantit.research.us_returns import adjusted

                px = pd.read_parquet(root / f"us_{symbol}.parquet")
                if symbol == "SQ":
                    px = pd.concat(
                        [px.loc[:"2025-01-17"], pd.read_parquet(root / "block_XYZ.parquet")],
                        verify_integrity=True,
                    )
                prices[symbol] = adjusted(root, symbol, px).open
        raw[symbol] = annual(rows, venue)
        metadata[symbol] = {"sha256": hashlib.sha256(content).hexdigest(), "rows": len(rows)}
    return raw, prices, metadata


def rank_ic(values, forward):
    """Equal-weight monthly Spearman IC. Ignore months with fewer than 15 pairs."""
    a, b = values.align(forward, join="inner")
    mask = a.notna() & b.notna()
    x, y = a.where(mask).rank(axis=1), b.where(mask).rank(axis=1)
    x, y = x.sub(x.mean(axis=1), axis=0), y.sub(y.mean(axis=1), axis=0)
    scale = ((x * x).sum(axis=1) * (y * y).sum(axis=1)) ** 0.5
    scores = (x * y).sum(axis=1).div(scale.where(scale > 0)).where(mask.sum(axis=1) >= 15).dropna()
    return (round(float(scores.mean()), 6) if len(scores) >= 12 else None), len(scores)


def market_views(raw, prices, venue, asof):
    if venue == "hk":
        dates = pd.date_range("2015-12-31", f"{asof.year-1}-12-31", freq=pd.offsets.YearEnd())
        aligned = {
            s: f.set_index(f.period.dt.year)
            .drop(columns=["available", "period"])
            .loc[lambda z: ~z.index.duplicated(keep="last")]
            .reindex(dates.year)
            .set_axis(dates)
            for s, f in raw.items()
            if not f.empty
        }
    else:
        p = pd.concat(prices, axis=1).sort_index().loc[:asof]
        if p.empty:
            return {}
        period = p.index.to_period("M")
        first = p.loc[~period.duplicated()].set_axis(period.unique())
        first = first.where(first > 0).reindex(pd.period_range(period.min(), period.max(), freq="M"))
        forward = first.shift(-2) / first.shift(-1) - 1
        forward.index = forward.index.to_timestamp("M")
        dates = pd.date_range("2016-01-31", p.index[-1], freq=pd.offsets.MonthEnd()).union(p.index[-1:])
        aligned = {s: align(f, dates) for s, f in raw.items() if not f.empty}
    if not aligned or dates.empty:
        return {}
    panel = pd.concat(aligned, axis=1)
    result = {}
    for key, name, unit, _ in definitions():
        values = panel.xs(key, axis=1, level=1)
        latest = values.iloc[-1].dropna()
        if len(latest) < 3:
            continue
        median = values.median(axis=1).where(values.count(axis=1) >= 3).dropna()
        low = key.removesuffix("_delta") in LOW or key == "margin_gap"
        best = latest.sort_values(ascending=low, kind="stable").head(10)
        ic, nobs = rank_ic(values, forward) if venue != "hk" else (None, 0)
        result[key] = dict(
            venue=venue,
            n=len(latest),
            asof=str(dates[-1].date()),
            ic=ic,
            icMonths=nobs,
            unit=unit,
            axis="fiscalYear" if venue == "hk" else "asOf",
            lowFirst=low,
            series=[dict(date=str(d.date()), value=round(float(x), 6)) for d, x in median.items()],
            top=[
                dict(symbol="XYZ" if s == "SQ" else s, value=round(float(x), 6)) for s, x in best.items()
            ],
        )
    return result


def build(root, cn_root=None, asof=None):
    root = Path(root)
    cn_root = Path(cn_root) if cn_root else Path.home() / ".quantit/cn_durable"
    asof = pd.Timestamp(asof or pd.Timestamp.now(tz="Asia/Shanghai").date())
    coverage, views, hashes = {}, {}, {}
    for v in MARKETS:
        raw, prices, metadata = read_inputs(root, v, cn_root)
        hashes[v] = metadata
        if not raw:
            continue
        views[v] = market_views(raw, prices, v, asof)
        coverage[v] = dict(
            symbols=len(raw),
            annualReports=sum(map(len, raw.values())),
            factors=len(views[v]),
            icSupported=any(m["ic"] is not None for m in views[v].values()),
            maxIcMonths=max((m["icMonths"] for m in views[v].values()), default=0),
        )
    factors = []
    for key, name, unit, formula in definitions():
        markets = [view[key] for view in views.values() if key in view]
        if not markets:
            continue
        lower = markets[0]["lowFirst"]
        hint = (
            "数值低者在前，排查异常负值和行业差异。"
            if lower
            else "数值高者在前，排查低基数、杠杆和一次性损益。"
        )
        hint += "IC 使用原值方向。港股按财年展示，缺公告日不算 IC。"
        factors.append(
            dict(
                id="fund_" + key,
                name=name,
                group="基本面",
                description="年度财报截面中位数。A、美股按已知日，港股按财年。",
                formula=formula,
                advice=hint,
                source="东方财富 F10 年报 · A 股经营韧性库 / 美港主要指标",
                markets=markets,
            )
        )
    archive = root / "fundamentals"
    archive.mkdir(parents=True, exist_ok=True)
    (archive / "input_sha256.json").write_text(json.dumps(hashes, sort_keys=True))
    return dict(
        coverage=coverage,
        factors=factors,
        notes=[
            "年报口径。A 股按公告日与更新日较晚者加一天，美股公告日加一天。报告期超两年剔除。当前供应商修订数据并非完整历史版本。",
            "美股多期年报常共用较晚的公告日，保守使用来源日期。有效月不足 12 个月时不展示 IC。",
            "港股缺少公告日期，按完整财年分组，日期为财年所属年份末，不作可交易时间或 IC。",
            "IC 是原值与下月首开至再下月首开的截面秩相关均值，每月需 15 对且至少 12 个月。当前名单有选样与幸存者偏差。",
            "图为每期至少三只有值股票的中位数，名单显示最新原值，缺值不补零。跨行业财务口径不同，排名仅用于研究。",
        ],
    )
