"""Dated operating resilience, audit and disclosure evidence for the broad pool."""
from __future__ import annotations
from pathlib import Path
import json
import re
import numpy as np
import pandas as pd
from quantit.data.cn_quality import financial_events, build_panel
from quantit.data.cn_durable_pool import DURABLE_CANDIDATES
from quantit.research.cn_quality_swing import range_features

VERSION = "durable-range-v2"
HARD_NOTICE = re.compile(r"立案调查|立案告知|行政处罚决定|行政处罚事先|债务逾期|无法偿还|重大诉讼|退市风险警示|实施其他风险警示|控股股东.*冻结|实际控制人.*被.*(拘留|逮捕|留置)")


def data_root():
    return Path.home()/".quantit/cn_durable"


def load_snapshot(root=None):
    root=Path(root) if root else data_root()
    pointer=root/"current.json"
    if not pointer.exists():return {},{}
    manifest=json.loads(pointer.read_text())
    dest=root/"snapshots"/manifest["snapshot"]
    return {s:pd.read_parquet(dest/"panels"/f"{s}.parquet") for s in manifest["symbols"]},manifest


def request_refresh(cutoff, today):
    """Refresh in a separate process; readers keep the last complete snapshot."""
    import os, subprocess, sys
    from quantit.data.cn_quality import atomic_json
    root=data_root();pointer=root/"current.json";attempt=root/"refresh-attempt.json"
    manifest=json.loads(pointer.read_text()) if pointer.exists() else {}
    previous=json.loads(attempt.read_text()) if attempt.exists() else {}
    if manifest.get("fetched_at", "")[:10]==str(today) or previous.get("day")==str(today):return
    if previous.get("pid"):
        try:
            os.kill(previous["pid"],0)
            return
        except ProcessLookupError:pass
    repo=Path(__file__).resolve().parents[2]
    python=Path(os.environ.get("QUANTIT_DURABLE_PYTHON",str(repo/".venv311/bin/python")))
    if not python.exists():python=Path(sys.executable)
    root.mkdir(parents=True,exist_ok=True)
    with (root/"refresh.log").open("a") as log:
        process=subprocess.Popen([str(python),str(repo/"scripts/build_cn_durable_pool.py"),"--output",str(root/"refresh-cache"),
            "--end",str(cutoff.date()),"--refresh","--strict-only","--publish"],cwd=repo,
            env={**os.environ,"PYTHONPATH":str(repo)},stdout=log,stderr=log,start_new_session=True)
    atomic_json(attempt,{"day":str(today),"pid":process.pid})


def audit_opinion(text):
    """Return unknown instead of treating absent evidence as a clean audit."""
    compact=re.sub(r"\s+", "", text)
    if any(x in compact for x in ["出具了保留意见","出具保留意见","出具了否定意见","出具无法表示意见","带强调事项段的无保留意见"]):
        return "nonstandard"
    if "标准无保留意见" in compact or "出具无保留意见的审计报告" in compact:return "standard"
    tail=compact.split("非标准审计意见提示",1)[-1][:35] if "非标准审计意见提示" in compact else ""
    # Both the explicit checkmark and loss of checkmark in the text feed are handled.
    if re.search(r"^□适用[√✓☑？]?不适用",tail) or re.search(r"^[√✓☑？]不适用",tail):return "standard"
    if re.search(r"^[√✓☑？]?适用□不适用",tail):return "nonstandard"
    return "unknown"


def durable_events(rows,model,approximate=False):
    rows=[dict(r,UPDATE_DATE=r.get("NOTICE_DATE")) for r in rows] if approximate else rows
    events=financial_events(rows,model)
    if events.empty:return events
    f=pd.DataFrame(rows)
    for col in ["NOTICE_DATE","UPDATE_DATE","REPORT_DATE"]:
        f[col]=pd.to_datetime(f[col],errors="coerce")
    f["available"]=f[["NOTICE_DATE","UPDATE_DATE"]].max(axis=1)+pd.Timedelta(days=1)
    fields=["KCFJCXSYJLR","ROEJQ","MGJYXJJE","EPSJB","BPS","ZCFZL","PARENTNETPROFIT",
            "KCFJCXSYJLRTZ","TOTALOPERATEREVETZ","NONPERLOAN","BLDKBBL","HXYJBCZL"]
    for col in fields:f[col]=pd.to_numeric(f[col],errors="coerce")
    for day in events.index:
        known=f[f.available.le(day)].sort_values(["REPORT_DATE","available"]).drop_duplicates("REPORT_DATE",keep="last")
        latest=known.iloc[-1];annual=known[known.REPORT_DATE.dt.month.eq(12)].tail(5)
        reasons=[]
        complete=len(annual)==5 and annual.REPORT_DATE.dt.year.diff().dropna().eq(1).all()
        if not complete:reasons.append("缺少连续五个已知年度")
        required=["KCFJCXSYJLR","ROEJQ"]+([] if model=="bank" else ["MGJYXJJE","EPSJB"])
        if annual[required].isna().any().any():reasons.append("年度经营指标缺失")
        if annual.KCFJCXSYJLR.gt(0).sum()<4 or not annual.KCFJCXSYJLR.tail(2).gt(0).all():reasons.append("盈利连续性不足")
        roe=float(annual.ROEJQ.median())
        if not np.isfinite(roe) or roe<(8 if model=="bank" else 5 if model=="utility" else 4):reasons.append("资本回报过低")
        if not np.isfinite(latest.BPS) or latest.BPS<=0:reasons.append("净资产非正或缺失")
        if not np.isfinite(latest.KCFJCXSYJLR) or latest.KCFJCXSYJLR<=0:reasons.append("最新扣非亏损或缺失")
        if not np.isfinite(latest.KCFJCXSYJLRTZ) or latest.KCFJCXSYJLRTZ < -50:reasons.append("最新扣非利润下降超过50%或缺失")
        if not np.isfinite(latest.TOTALOPERATEREVETZ) or latest.TOTALOPERATEREVETZ < -25:reasons.append("最新收入下降超过25%或缺失")
        conversion=np.nan
        if model=="bank":
            values=[latest.NONPERLOAN,latest.BLDKBBL,latest.HXYJBCZL]
            if not np.isfinite(values).all() or latest.NONPERLOAN>2 or latest.BLDKBBL<150 or latest.HXYJBCZL<10:
                reasons.append("银行资产质量或资本门槛未通过")
        else:
            conversion=annual.MGJYXJJE.sum()/annual.EPSJB.sum() if annual.EPSJB.sum()>0 else 0
            if annual.MGJYXJJE.gt(0).sum()<4 or conversion<.65:reasons.append("经营现金流持续性或转化不足")
            if not np.isfinite(latest.ZCFZL) or latest.ZCFZL>(80 if model=="utility" else 70):reasons.append("负债率过高或缺失")
        tier="A" if (not reasons and roe>=10 and annual.KCFJCXSYJLR.gt(0).all() and (model=="bank" or conversion>=.8)) else "B"
        events.loc[day,"quality_ok"]=not reasons
        events.loc[day,"quality_reason"]="；".join(reasons) or f"经营韧性{tier}档：盈利、现金流及行业财务门槛通过"
        events.loc[day,"quality_tier"]=tier if not reasons else "excluded"
        events.loc[day,"cash_conversion"]=conversion
        events.loc[day,"annual_last_year"]=int(annual.REPORT_DATE.dt.year.max()) if len(annual) else np.nan
    return events


def build_durable_panel(prices,rows,model,notices,audits,pledges,approximate=False):
    p=range_features(build_panel(prices,durable_events(rows,model,approximate),model))
    if "quality_tier" not in p:p["quality_tier"]="excluded"
    p["financial_quality_ok"]=p.quality_ok
    risks=[]
    for n in notices:
        if HARD_NOTICE.search(n["title"]):
            risks.append((pd.Timestamp(n["notice_date"])+pd.Timedelta(days=1),n["title"]))
    ae=[(pd.Timestamp(a["notice_date"])+pd.Timedelta(days=1),a["opinion"],a["title"]) for a in audits]
    ae.sort()
    pe=sorted([(pd.Timestamp(x["TRADE_DATE"])+pd.Timedelta(days=3),float(x["PLEDGE_RATIO"])) for x in pledges])
    # Risk source coverage is explicit; before the collected notice interval is unknown.
    risk_ok=[];risk_reason=[];opinions=[];ratios=[];unknown_only=[]
    for day in p.index:
        reason=[]
        if day<pd.Timestamp("2025-10-24"):reason.append("尚未覆盖该日重大公告排查")
        known=[a for a in ae if a[0]<=day]
        opinion=known[-1][1] if known else "unknown"
        if not known or (day-known[-1][0]).days>550:opinion="unknown"
        if opinion!="standard":reason.append("年报审计意见非标或证据缺失")
        hits=[title for date,title in risks if date<=day and (day-date).days<=365]
        if hits:reason.append("重大风险公告命中待人工复核："+hits[-1])
        pledge=[x for x in pe if x[0]<=day]
        ratio=pledge[-1][1] if pledge and (day-pledge[-1][0]).days<=45 else np.nan
        if not np.isfinite(ratio):reason.append("质押比例证据缺失/过期")
        elif ratio>=30:reason.append("总股本质押比例达到30%")
        risk_ok.append(not reason)
        risk_reason.append("；".join(reason) or "已覆盖审计、重大公告标题及质押门槛；非零风险保证")
        opinions.append(opinion);ratios.append(ratio)
        unknown_only.append(bool(reason) and opinion!="nonstandard" and not hits and not (np.isfinite(ratio) and ratio>=30))
    p["risk_ok"],p["risk_reason"],p["audit_opinion"],p["pledge_ratio"]=risk_ok,risk_reason,opinions,ratios
    p["quality_ok"]=p.financial_quality_ok & p.risk_ok.astype(bool)
    p["risk_unknown_only"]=pd.Series(unknown_only,index=p.index) & p.financial_quality_ok.astype(bool)
    p.loc[~p.risk_ok.astype(bool),"quality_reason"]=p.loc[~p.risk_ok.astype(bool),"risk_reason"]
    return annual_window_freshness(p)


def annual_window_freshness(panel):
    """Do not substitute five ancient known reports for the latest five years."""
    p=panel.copy()
    expected=pd.Series(p.index.year-(p.index.month<5).astype(int)-1,index=p.index)
    recent=p.annual_last_year.ge(expected).fillna(False)
    p["financial_quality_ok"]=p.financial_quality_ok & recent
    p["quality_ok"]=p.quality_ok & recent
    p["risk_unknown_only"]=p.risk_unknown_only & p.financial_quality_ok
    p.loc[~recent,"quality_reason"]="最近应披露年度财务版本不可用；禁止用更早五年代替"
    return p
