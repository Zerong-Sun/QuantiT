"""Dated Hong Kong annual reports and historical book-to-price on the expanded panel."""
from concurrent.futures import ThreadPoolExecutor
from html import unescape
import json
import re

import numpy as np
import pandas as pd
import requests

from scripts.build_fundamental_lab import ROOT, sync, write_json

WIDE = ROOT/"validation/hk_expanded"
HKEX = "https://www1.hkexnews.hk/search/"


def announcements(symbol):
    code = symbol[:4].zfill(5)
    r = requests.get(HKEX+"prefix.do", params=dict(callback="callback",lang="EN",type="A",
                     name=code, market="SEHK"),timeout=15)
    r.raise_for_status()
    matches = [x for x in json.loads(r.text.split("(",1)[1].rsplit(")",1)[0])["stockInfo"]
               if x["code"] == code]
    if len(matches) != 1:
        raise ValueError("No unique HKEX entity")
    p = dict(sortDir=0,sortByOptions="DateTime",category=0,market="SEHK",
             stockId=matches[0]["stockId"], documentType="-1",fromDate=20220101,
             toDate=20261215,title="ANNUAL REPORT",searchType=1,t1code=-2,t2Gcode=-2,
             t2code=-2,rowRange=100,lang="EN")
    response = requests.get(HKEX+"titleSearchServlet.do",params=p,timeout=20)
    response.raise_for_status()
    rows = json.loads(response.json()["result"])
    return [dict(title=unescape(x["TITLE"]), time=x["DATE_TIME"], link=x["FILE_LINK"])
            for x in rows if "[Annual Report" in unescape(x["LONG_TEXT"])
            and code in re.findall(r"\d{5}",x["STOCK_CODE"])]


def fetch(root=WIDE):
    from akshare.stock_feature.stock_hk_valuation_baidu import stock_hk_valuation_baidu

    sync(root)
    symbols = pd.read_csv(root/"members.csv",index_col=0).columns

    def load(symbol):
        for kind in ("reports_v2","pb"):
            path = root/kind/f"{symbol}.json"
            if kind == "reports_v2" and (root/"reports"/f"{symbol}.json").exists():
                continue
            if path.exists():
                continue
            try:
                if kind == "reports_v2":
                    rows = announcements(symbol)
                else:
                    df = stock_hk_valuation_baidu(symbol[:4].zfill(5),"市净率","全部")
                    rows = [[str(d), float(v)] for d,v in df.dropna().values]
                if not rows:
                    raise ValueError("No usable observations")
                write_json(path,rows)
            except (ValueError, OSError, KeyError, IndexError, TypeError) as exc:
                print(symbol,kind,str(exc)[:120],flush=True)

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(load,symbols))


def dated(rows, reports, *, first_filing=False):
    """Only match a named single calendar year to a December financial year-end."""
    stamps = {}
    for doc in reports:
        years=set(re.findall(r"20\d{2}",doc["title"]))
        if len(years)!=1 or not re.search(r"annual report",doc["title"],re.I):
            continue
        year=int(next(iter(years)))
        stamp=pd.to_datetime(doc["time"],format="%d/%m/%Y %H:%M").normalize()
        if stamp.year==year+1 and stamp.month<=6:
            choose = min if first_filing else max
            stamps[year]=choose(stamps.get(year,stamp),stamp)
    data=[]
    for row in rows:
        end=pd.Timestamp(row["REPORT_DATE"])
        if end.year in stamps and (end.month,end.day)==(12,31):
            data.append(dict(available=stamps[end.year]+pd.Timedelta(days=1),end=end,
                             roe=row.get("ROE_AVG"),roa=row.get("ROA"),cash=row.get("OCF_SALES")))
    return pd.DataFrame(data)


def valuations(rows, dates, lag=31):
    p=pd.DataFrame(rows,columns=["date","pb"])
    p["date"]=pd.to_datetime(p.date)
    p=p.sort_values("date").drop_duplicates("date",keep="last")
    lookup=dates-pd.Timedelta(days=lag)
    table=p.set_index("date").reindex(lookup,method="ffill",tolerance=pd.Timedelta(days=35))
    return (1/table.pb.where(table.pb>0)).set_axis(dates)


def inputs(y,root=WIDE):
    dates=(y.index-1).to_timestamp("M")
    data={}
    matches=0
    for symbol in y:
        paths=[root/kind/f"{symbol}.json" for kind in ("reports_v2","reports")]
        file=next((p for p in paths if p.exists()),None)
        facts=root/"fundamentals"/f"hk_{symbol}.json"
        price=root/"pb"/f"{symbol}.json"
        if not (file and facts.exists() and price.exists()):
            continue
        rows=dated(json.loads(facts.read_text())["rows"],json.loads(file.read_text()))
        if rows.empty:
            continue
        matches+=len(rows)
        panel=rows.sort_values("available").set_index("available").reindex(dates,method="ffill")
        fields=panel[["roe","roa","cash"]].apply(pd.to_numeric,errors="coerce")
        fields=fields.where((dates-panel.end).dt.days.between(1,730))
        fields["cheap"]=valuations(json.loads(price.read_text()),dates)
        data[symbol]=fields.set_axis(y.index)
    cols=pd.concat(data,axis=1)
    print("matched",matches,"symbols",len(data),flush=True)
    return {k:cols.xs(k,level=1,axis=1).reindex_like(y) for k in ["roe","roa","cash","cheap"]},matches


def evaluate():
    from scripts.next_master import frozen_factor,align
    from quantit.research.factor_lab import local_panel,COST
    from quantit.research.factor_mining import ranks
    from quantit.research.focus import compare,annual
    from scripts.expand_focus_hk import cash_event
    r,extra,mask,y,_,flags=local_panel(WIDE,"hk")
    y=y.loc["2024":].copy()
    members=pd.read_csv(WIDE/"members.csv",index_col=0)
    members.index=pd.PeriodIndex(members.index,freq="M")
    members=members.reindex_like(y).eq(1)
    cash_event(y,flags,pd.read_parquet(WIDE/"hk_0011.HK.parquet").loc["2026-01"].open.iloc[0])
    scores,matches=inputs(y)
    scores["factor"]=frozen_factor(r,extra,mask,members)
    scores,common=align(scores,members,flags)
    ranked={k:ranks(v) for k,v in scores.items()}
    factor=ranked["factor"]
    quality=(ranked["roe"]+ranked["roa"])/2
    cash=ranked["cash"]
    value=ranked["cheap"]
    fund=(quality+cash+value)/3
    runs=[]
    for key,label,score in [("base","原量价",factor),("quality","量价＋盈利质量",factor+quality),
                            ("cash","量价＋经营现金流率",factor+cash),("value","量价＋低市净率",factor+value),
                            ("fund","质量、现金流与估值",fund),("all","量价与三项基本面各半",factor+fund)]:
        report=compare(key,"年报共同池 · "+label,score,y,flags,COST["hk"])[0]
        runs.append(report)
        print(label,report["annual"],report["base"],flush=True)
    count=common.sum(axis=1)
    years=[]
    for year in ("2024","2025","2026"):
        def result(run):
            return annual(pd.Series([x["net"] for x in run["series"] if x["date"].startswith(year)]))
        years.append(f"{year} 年 {(result(runs[-1])-result(runs[0]))*100:+.2f}")
    notes=[f"116 只港股中，按港交所年报标题年份匹配 {matches} 份 12 月结年报。2024-01 至 2026-11 有 {common.any().sum()} 只进入共同池，每月 {count.min()}–{count.max()} 只。缺值剔除，金融行业覆盖不足。",
           "使用可匹配的年报披露日次日起的东方财富 ROE、ROA 和经营现金流占收入比。历史市净率取百度正值，额外滞后 31 天。数据可能经过修订，仅作敏感性检验。",
           "基本面三项等权，和量价各占一半。相对同池原量价的分年净年化差为 "+ "、".join(years)+" 个百分点，2026 年仅含前 11 个月。"]
    print(notes)
    return dict(variants=runs,notes=notes)


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--fetch",action="store_true")
    if parser.parse_args().fetch:
        fetch()
    write_json(ROOT/"validation/next_hk.json",evaluate())
