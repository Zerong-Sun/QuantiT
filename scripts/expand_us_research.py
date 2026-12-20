"""Independent historical S&P 500 research universe and realized cash mergers."""
from __future__ import annotations

import csv
import json
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from scripts.audit_us_membership import ROOT, fetch_bars, load_history, monthly
from quantit.research.us_returns import download_actions, reinvest
from quantit.research.focus import metrics

V = ROOT/"validation"
D = V/"next_us"
EXITS = "TWTR ATVI CERN CTXS XLNX NLSN ABMD VAR TIF K JNPR".split()


def universe():
    with (V/"sp500_addition_2026-11-05.csv").open() as src:
        return {r["Symbol"]:r["GICS Sector"] for r in csv.DictReader(src)}


def fetch(s):
    try:
        folder = V/"us_prior_quotes" if s in EXITS else D
        folder.mkdir(exist_ok=True)
        target=folder/f"{s}.parquet"
        if not target.exists():
            bars=fetch_bars(folder,s,False)
            bars.to_parquet(target)
        download_actions(D,s)
        return None
    except Exception as e:
        return (s,str(e)[:120])


def download():
    D.mkdir(parents=True,exist_ok=True)
    symbols=[s for s in groups() if not (ROOT/f"us_{s}.parquet").exists()]
    with ThreadPoolExecutor(6) as pool:
        errors=list(filter(None,pool.map(fetch,symbols)))
    print("Requested",len(symbols),"Errors",len(errors),errors[:4],flush=True)
    (D/"errors.json").write_text(json.dumps(errors))

FORMER = {
    "Consumer Discretionary":"WHR VFC ETSY BBWI BWA CZR KMX MHK LKQ",
    "Consumer Staples":"K LW CPB CAG TAP",
    "Financials":"ZION CMA MKTX",
    "Health Care":"XRAY BIO CTLT TFX MOH",
    "Industrials":"RHI AAL BLDR",
    "Information Technology":"QRVO JNPR ENPH PAYC EPAM TTD",
    "Communication Services":"MTCH",
    "Materials":"CE FMC EMN",
    "Real Estate":"AVB EQR"
}
def groups():
    return {**universe(),**{s:g for g,names in FORMER.items() for s in names.split()}}

CASH = {"CTLT":("2024-12-18",63.50),"JNPR":("2025-07-02",40.),"K":("2025-12-11",83.50)}
WIDE=D/"panel"


def adjusted_input(bars, actions):
    """Reconstruct Sina's adjusted quote input before dividend reinvestment."""
    bars=bars.copy()
    bars.index=bars.index.tz_localize(None)
    steps=pd.DataFrame(actions).set_index("d").astype(float).sort_index()
    steps.index=pd.to_datetime(steps.index)
    step=steps.reindex(bars.index,method="ffill")
    for field in ("open","high","low","close"):
        bars[field]=bars[field]*step.f+step.c
    return bars


def build_panel():
    WIDE.mkdir(parents=True,exist_ok=True)
    records=[]
    errors={}
    for s in sorted(groups()):
        try:
            target=ROOT/f"us_{s}.parquet"
            if target.exists():
                acts=(ROOT/f"actions_{s}.json").read_text()
                bars=pd.read_parquet(target)
            else:
                acts=(D/f"actions_{s}.json").read_text()
                folder=V/"us_prior_quotes" if s in EXITS else D
                bars=adjusted_input(pd.read_parquet(folder/f"{s}.parquet"),json.loads(acts))
            nav=reinvest(bars,json.loads(acts))
            if s in CASH:
                date,amount=CASH[s]
                if not 1<=(pd.Timestamp(date)-bars.index[-1]).days<=6 or abs(nav.raw_close.iloc[-1]/amount-1)>.05:
                    raise ValueError("cash event price/date mismatch")
            elif bars.index[-1]<pd.Timestamp("2026-11-02"):
                raise ValueError("stale quote")
            jump=nav.close.pct_change(fill_method=None).loc["2023":].abs().max()
            if jump>.65:
                raise ValueError(f"large price move {jump:.2f}")
            bars.to_parquet(WIDE/f"us_{s}.parquet")
            (WIDE/f"actions_{s}.json").write_text(acts)
            records.append(dict(venue="us",symbol=s))
        except (FileNotFoundError,ValueError,KeyError,IndexError) as exc:
            errors[s]=str(exc)
    print("Panel",len(records),errors,flush=True)
    (WIDE/"manifest.json").write_text(json.dumps(records))
    (D/"excluded.json").write_text(json.dumps(errors))


def cash_events(y, flags):
    from quantit.research.us_returns import adjusted
    for name, (day, price) in CASH.items():
        t = pd.Period(day, freq="M")
        bars = pd.read_parquet(WIDE/f"us_{name}.parquet")
        nav = adjusted(WIDE,name,bars)
        terminal = nav.close.iloc[-1] * price / nav.raw_close.iloc[-1]
        y.at[t,name] = terminal / nav.loc[str(t)].open.iloc[0] - 1
        # Release the claim at the following rebalance. No new stock trades.
        flags.at[t+1,name] = True


def inputs():
    from quantit.research.factor_lab import local_panel
    from quantit.research.factor_mining import candidates,ranks
    r,extra,mask,y,_,flags=local_panel(WIDE,"us")
    y=y.loc["2024":].copy()
    cash_events(y,flags)
    records=load_history(V,True)
    active={}
    counts={}
    for date,_,_,names in monthly(records,y.columns):
        t=pd.Period(date,freq="M")
        if t in y.index:
            active[t]=[int(s in names or (s=="XYZ" and "SQ" in names)) for s in y.columns]
            counts[t]=len(names)
    members=pd.DataFrame.from_dict(active,orient="index",columns=y.columns).reindex_like(y)
    assert not members.isna().any().any()
    print("membership",members.sum(axis=1).agg(["min","max"]),members.sum().sum(),sum(counts.values()),flush=True)
    for s,(day,_) in CASH.items():
        t=pd.Period(day,freq="M")
        print(s, members.at[t,s],y.at[t,s],flush=True)
        assert not members.loc[t+1:,s].any()
    data=json.loads((ROOT/"results/mining.json").read_text())
    frozen={f["id"]:m["direction"] for f in data["factors"] for m in f["markets"]
            if m["venue"]=="us" and m["selected"]}
    scores=[ranks(s.values.reindex_like(y).where(members.eq(1)))*frozen[s.key]
            for s in candidates(r,extra,mask) if s.key in frozen]
    if not scores or len(scores)!=len(frozen):
        raise ValueError("Frozen factor definitions missing")
    score=sum(scores)/len(scores)
    return score,y,flags.loc[y.index],members,sum(counts.values())


def sector_cap(target, flags, group, limit):
    """Water-fill equal per-name allocations subject to sector budgets."""
    locked=target.where(~flags,0.)
    remaining=(limit-locked.groupby(group).sum()).clip(lower=0.)
    live=(target>0)&flags
    while live.any():
        share=(1-locked.sum())/live.sum()
        demand=live.groupby(group).sum()*share
        binding=demand.gt(remaining+1e-12)
        if not binding.any():
            locked.loc[live]=share
            break
        for g in binding[binding].index:
            mask=live&group.eq(g)
            locked.loc[mask]=remaining[g]/mask.sum()
            live.loc[mask]=False
    return locked


def replay(score,y,flags,group,cap=None,broad=False):
    from quantit.research.factor_lab import weights, COST
    old=pd.Series(0.,index=y.columns)
    path,rows=[],[]
    cost=COST["us"]
    for t in y.index:
        w=weights(score.loc[t],old,flags.loc[t],broad=broad,all_tradable=True)
        if cap:
            w=sector_cap(w,flags.loc[t],group,cap)
        if y.loc[t,w>0].isna().any() or w.min()<0 or w.sum()>1+1e-8:
            raise ValueError("Invalid allocation or unpriced position")
        traded=(w-old).abs().sum()
        gross=(w*y.loc[t]).sum()
        old=w*(1+y.loc[t].fillna(0))/(1+gross)
        if t==y.index[-1]:
            traded+=old.sum()
        rows.append((traded,(1+gross)*(1-cost*traded)-1,(1+gross)*(1-2*cost*traded)-1))
        path.append(w)
    return pd.DataFrame(rows,index=y.index,columns=["turnover","net","stress"]),pd.DataFrame(path,index=y.index)


def run(score,y,flags,members,n):
    group=pd.Series(groups()).reindex(y.columns)
    if group.isna().any():
        raise ValueError("Unknown sector")
    base,bw=replay(score,y,flags,group,broad=True)
    variants=[]
    audit={}
    for cap in (None,.25,.20,.15):
        key="free" if cap is None else str(int(cap*100))
        perf,w=replay(score,y,flags,group,cap)
        peak=w.T.groupby(group).sum().max().max()
        label="无行业上限" if cap is None else f"行业上限 {cap:.0%}"
        variants.append(metrics("us500_"+key,"标普扩容 · "+label,perf,base))
        audit[key]=dict(peak=peak,minimum=w.sum(axis=1).min(),
                        cashEvents={k:[w.at[pd.Period(d,freq="M"),k],bw.at[pd.Period(d,freq="M"),k]]
                                    for k,(d,_) in CASH.items()})
        print(key,peak,variants[-1]["annual"],variants[-1]["base"],flush=True)
    valid=score.notna()&flags
    notes=[
        f"2024-01 至 2026-10，扩容 {len(group)} 列，逐月映射 {members.sum().sum():,}/{n:,} 个标普成分证券月。信号与开盘均可用 {valid.sum().sum():,} 个，每月 {valid.sum(axis=1).min()}–{valid.sum(axis=1).max()} 只。",
        f"沿用原多因子方向，在历史名单内重排。无约束时最大行业权重 {audit['free']['peak']:.2%}。行业为静态分类，单边成本 10 基点。未覆盖所有退市证券，仍有幸存者偏差。",
        "CTLT、JNPR、K 分别按每股 63.50、40、83.50 美元现金对价计入退出月，假设下月首开可用。三笔均仅在等权基准持有，策略当月没有对应仓位。"]
    (D/"audit.json").write_text(json.dumps(audit,allow_nan=False))
    dest=V/"next_us.json"
    dest.with_suffix(".tmp").write_text(json.dumps(dict(variants=variants,notes=notes),ensure_ascii=False,allow_nan=False))
    dest.with_suffix(".tmp").replace(dest)


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--fetch",action="store_true")
    parser.add_argument("--rebuild",action="store_true")
    args=parser.parse_args()
    if args.fetch:
        download()
    if args.fetch or args.rebuild:
        build_panel()
    run(*inputs())
