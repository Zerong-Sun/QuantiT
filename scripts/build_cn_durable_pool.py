"""Build dated evidence and an immutable broad-pool snapshot; publish only explicitly."""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor, as_completed
from datetime import datetime,timezone
from pathlib import Path
import argparse,json,hashlib,math,time,shutil
import requests
import pandas as pd
from quantit.data.cn_quality import atomic_json,yahoo_prices
from quantit.data.cn_durable import audit_opinion,build_durable_panel,data_root
from quantit.data.cn_durable_pool import DURABLE_CANDIDATES,POOL_VERSION

ROOT=Path("research/cn-durable-pool-2026-10-25")
URL="https://datacenter-web.eastmoney.com/api/data/v1/get"


def get(url,params=None):
    error=None
    for attempt in range(3):
        try:
            r=requests.get(url,params=params,headers={"User-Agent":"Mozilla/5.0"},timeout=25)
            r.raise_for_status();return r.json()
        except Exception as exc:
            error=exc;time.sleep(.3*(attempt+1))
    raise error


def fetch_symbol(symbol,raw,end,refresh=False):
    def cached(label,url,params):
        path=raw/f"{symbol}-{label}.json"
        if path.exists() and not refresh:return json.loads(path.read_text())
        j=get(url,params);atomic_json(path,j);return j
    code=symbol[:6]
    financial=cached("financial","https://datacenter.eastmoney.com/securities/api/data/get",{
        "type":"RPT_F10_FINANCE_MAINFINADATA","sty":"APP_F10_MAINFINADATA","filter":f'(SECUCODE="{symbol.replace(".SS",".SH")}")',
        "p":1,"ps":200,"sr":-1,"st":"REPORT_DATE","source":"HSF10","client":"PC"})
    rows=financial.get("result",{}).get("data",[])
    if not rows:raise ValueError(f"{symbol}: missing financial rows")
    prices=cached("prices",f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",{"range":"10y","interval":"1d","events":"div,splits"})
    f=yahoo_prices(prices).loc[:end]
    if len(f)<1000:raise ValueError(f"{symbol}: insufficient price history")
    if (pd.Timestamp(end)-f.index[-1]).days>7:raise ValueError(f"{symbol}: stale price")
    if (f.index.dayofweek>=5).any():raise ValueError(f"{symbol}: weekend price bars")
    notice_path=raw/f"{symbol}-notices.json"
    old=json.loads(notice_path.read_text()) if notice_path.exists() else None
    if old and not refresh:notices=old
    else:
        begin=(pd.Timestamp(end)-pd.Timedelta(days=20)).strftime("%Y-%m-%d") if old else "2024-10-24"
        allrows=[];page=1;total=None
        while total is None or len(allrows)<total:
            j=get("https://np-anotice-stock.eastmoney.com/api/security/ann",{"sr":-1,"page_size":100,"page_index":page,
                "ann_type":"A","stock_list":code,"begin_time":begin,"end_time":str(pd.Timestamp(end).date()+pd.Timedelta(days=2))})
            data=j.get("data",{});batch=data.get("list",[])
            if page==1 and data.get("total_hits")==0:
                total=0;break
            if not batch:raise ValueError(f"{symbol}: incomplete notice pagination")
            allrows.extend(batch);total=int(data["total_hits"]);page+=1
            if page>40:raise ValueError(f"{symbol}: notice pagination exceeded safety limit")
        combined={n["art_code"]:n for n in (old or {}).get("list",[])}
        combined.update({n["art_code"]:n for n in allrows})
        notices={"list":sorted(combined.values(),key=lambda x:x["notice_date"],reverse=True),"coverage_start":"2024-10-24",
            "coverage_end":str(pd.Timestamp(end).date()+pd.Timedelta(days=2)),"last_query_total":total,"last_query_fetched":len(allrows)}
        atomic_json(notice_path,notices)
    audit_rows=[]
    for year in (pd.Timestamp(end).year-2,pd.Timestamp(end).year-1):
        choices=[n for n in notices["list"] if str(year) in n["title"] and "年度报告摘要" in n["title"] and "英文" not in n["title"] and "半年度" not in n["title"]]
        if not choices:continue
        n=choices[0];path=raw/f'{symbol}-audit-{year}.json'
        body=json.loads(path.read_text()) if path.exists() else {}
        if body.get("data",{}).get("art_code")!=n["art_code"]:
            # The issuer PDF is the primary evidence; the HTML text API is unreliable.
            import fitz
            url=f"https://pdf.dfcfw.com/pdf/H2_{n['art_code']}_1.pdf"
            pdf_path=raw/f"{symbol}-audit-{year}-{n['art_code']}.pdf"
            if not pdf_path.exists():
                response=requests.get(url,headers={"User-Agent":"Mozilla/5.0"},timeout=35)
                response.raise_for_status()
                if not response.content.startswith(b"%PDF"):raise ValueError("Audit source is not PDF")
                pdf_path.write_bytes(response.content)
            with fitz.open(pdf_path) as document:
                content="\n".join(page.get_text() for page in document)
            body={"data":{"art_code":n["art_code"],"notice_content":content,"attach_url":url}}
            atomic_json(path,body)
        text=body.get("data",{}).get("notice_content","")
        audit_rows.append({"year":year,"title":n["title"],"notice_date":n["notice_date"],"art_code":n["art_code"],
            "opinion":audit_opinion(text),"url":body.get("data",{}).get("attach_url"),"characters":len(text)})
    atomic_json(raw/f"{symbol}-audits.json",audit_rows)
    return {"symbol":symbol,"bars":len(f),"last":str(f.index[-1].date()),"actual_name":rows[0]["SECURITY_NAME_ABBR"],
        "notices":len(notices["list"]),"audits":audit_rows}


def fetch_pledges(raw,end,refresh=False):
    path=raw/"pledges.json"
    if path.exists() and not refresh:return json.loads(path.read_text())
    codes=[s[:6] for s in DURABLE_CANDIDATES];rows=[]
    for offset in range(0,len(codes),20):
        values=','.join('"'+c+'"' for c in codes[offset:offset+20])
        query=f"(SECURITY_CODE in ({values}))(TRADE_DATE>='2025-09-01')(TRADE_DATE<='{end}')"
        page=1
        while True:
            j=get(URL,{"reportName":"RPT_CSDC_LIST","columns":"ALL","filter":query,
                "pageSize":500,"pageNumber":page,"sortColumns":"TRADE_DATE,SECURITY_CODE","sortTypes":"-1,1"})
            if not j.get("success"):raise ValueError(str(j))
            result=j.get("result")
            if not result:break
            rows.extend(result["data"])
            if page>=result["pages"]:break
            page+=1
    atomic_json(path,rows);return rows


def build_one(args):
    symbol,raw,dest,end,approx=args
    meta=DURABLE_CANDIDATES[symbol]
    rows=json.loads((raw/f"{symbol}-financial.json").read_text())["result"]["data"]
    f=yahoo_prices(json.loads((raw/f"{symbol}-prices.json").read_text())).loc[:end]
    notices=json.loads((raw/f"{symbol}-notices.json").read_text())["list"]
    audits=json.loads((raw/f"{symbol}-audits.json").read_text())
    pledges=[r for r in json.loads((raw/"pledges.json").read_text()) if r["SECURITY_CODE"]==symbol[:6]]
    panel=build_durable_panel(f,rows,meta["model"],notices,audits,pledges,approx)
    # A current risk-warning company is not certified from its old name.
    if any(x in rows[0]["SECURITY_NAME_ABBR"].upper() for x in ("ST","退")):
        panel.loc[panel.index>=pd.Timestamp(end),"quality_ok"]=False
        panel.loc[panel.index>=pd.Timestamp(end),"quality_reason"]="当前证券简称包含风险警示/退市标记"
    panel.to_parquet(dest/f"{symbol}.parquet")
    last=panel.iloc[-1]
    return {"symbol":symbol,**meta,"actual_name":rows[0]["SECURITY_NAME_ABBR"],"financial_quality_ok":bool(last.financial_quality_ok),
        "risk_ok":bool(last.risk_ok),"qualified":bool(last.quality_ok and last.financial_fresh),
        "tier":str(last.quality_tier),"reason":str(last.quality_reason),"audit_opinion":str(last.audit_opinion),
        "pledge_ratio":float(last.pledge_ratio) if pd.notna(last.pledge_ratio) else None,
        "range_amplitude":float(last.range_amplitude),"range_position":float(last.range_position),
        "financial_date":str(last.report_date.date()) if pd.notna(last.report_date) else None,
        "price_date":str(panel.index[-1].date()),
        "current_row":json.loads(panel.tail(1).to_json(orient="records",date_format="iso"))[0]}


def publish_snapshot(out,manifest):
    """Only move the pointer after the entire immutable snapshot has been copied."""
    target=data_root()/"snapshots"/manifest["snapshot"]
    target.mkdir(parents=True)
    shutil.copytree(out/"strict/panels",target/"panels")
    shutil.copytree(out/"sources",target/"sources")
    shutil.copy2(out/"strict/pool.json",target/"pool.json")
    atomic_json(target/"manifest.json",manifest)
    atomic_json(data_root()/"current.json",manifest)


def main():
    ap=argparse.ArgumentParser();ap.add_argument("--output",type=Path,default=ROOT);ap.add_argument("--end",default="2026-10-23")
    ap.add_argument("--refresh",action="store_true");ap.add_argument("--publish",action="store_true");ap.add_argument("--strict-only",action="store_true")
    args=ap.parse_args();out=args.output;raw=out/"sources";raw.mkdir(parents=True,exist_ok=True)
    atomic_json(out/"pool-contract.json",{"version":POOL_VERSION,"members":DURABLE_CANDIDATES,"defined_before_backtest":True,
        "purpose":"经营韧性筛选＋价格区间波段；不是无风险保证","end":args.end})
    results=[];errors={}
    with ThreadPoolExecutor(max_workers=6) as ex:
        pending={ex.submit(fetch_symbol,s,raw,args.end,args.refresh):s for s in DURABLE_CANDIDATES}
        pledge_future=ex.submit(fetch_pledges,raw,args.end,args.refresh)
        for future in as_completed(pending):
            s=pending[future]
            try:results.append(future.result());print("FETCH",len(results),s,flush=True)
            except Exception as exc:errors[s]=str(exc);print("ERROR",s,exc,flush=True)
        pledge_future.result()
    atomic_json(out/"fetch-audit.json",{"results":results,"errors":errors})
    if errors:raise SystemExit(f"Source failures {len(errors)}; cached completed sources can be retried")
    for mode in (["strict"] if args.strict_only else ["strict","announcement_approximate"]):
        dest=out/mode/"panels";dest.mkdir(parents=True,exist_ok=True)
        with ProcessPoolExecutor(max_workers=3) as ex:
            jobs=[(s,raw,dest,args.end,mode!="strict") for s in DURABLE_CANDIDATES]
            rows=list(ex.map(build_one,jobs))
        atomic_json(out/mode/"pool.json",rows)
        pd.DataFrame(rows).to_csv(out/mode/"pool.csv",index=False)
        print("BUILT",mode,"qualified",sum(r["qualified"] for r in rows),flush=True)
    stamp=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    manifest={"snapshot":stamp,"version":POOL_VERSION,"fetched_at":datetime.now(timezone.utc).isoformat(),
        "end":args.end,"symbols":list(DURABLE_CANDIDATES),"source_hashes":{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in raw.iterdir() if p.suffix in {".json",".pdf"}},
        "limitations":["Current candidate selection bias","Conservative vendor update dates, not archival financial vintages",
        "Risk screen covers annual audit, title-level major announcements and pledge ratios; full legal/accounting due diligence is incomplete",
        "No claim of guaranteed recovery or no hidden risks"]}
    atomic_json(out/"manifest.json",manifest)
    if args.publish:
        publish_snapshot(out,manifest)
    print("COMPLETE",flush=True)


if __name__=="__main__":main()
