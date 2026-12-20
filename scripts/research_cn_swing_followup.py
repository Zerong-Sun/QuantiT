"""Declared follow-up hypotheses after inspecting the first study's failures."""
from concurrent.futures import ProcessPoolExecutor
import pandas as pd
from quantit.data.cn_quality import atomic_json
from quantit.research.cn_quality_swing import RangeSwingStrategy, range_features
from quantit.research.cn_quality import replay
from quantit.research.cn_quality_annual import save_result
from scripts.research_cn_swing import ROOT, START, END, CANDIDATES, EXAMPLES


def one(job):
    universe, mode, name, start, end, params = job
    source = "announcement_approximate" if mode=="price_only" else mode
    names = CANDIDATES if universe=="quality" else EXAMPLES
    panels={s:range_features(pd.read_parquet(ROOT/source/"panels"/f"{s}.parquet")) for s in names}
    frames={s:f.loc[pd.Timestamp(start)-pd.Timedelta(days=600):end] for s,f in panels.items()}
    opts={"universe":list(names), "require_quality":mode!="price_only", "stop_loss":.15, **params}
    result=replay(frames,start,end,params=opts,strategy_class=RangeSwingStrategy,record_details=True)
    key=f"{universe}/{mode}/{start}_{end}/{name}"
    save_result(ROOT/"followup"/key,result)
    positions=pd.DataFrame(result["daily_positions"])
    m={"universe":universe,"mode":mode,"case":name,"start":start,"end":end,"params":opts,
       **result["metrics"],"path":key,"worst_position_float":float(positions.floating_return.min()) if not positions.empty else 0}
    atomic_json(ROOT/"followup"/key/"summary.json",m)
    print(universe,mode,name,start,m["total_return"],flush=True)
    return m


def main():
    jobs=[]
    for year in range(2021,2026):
        start,end=f"{year}-10-24",f"{year+1}-10-23"
        # Fixed midpoint of user's risk range; compare guarded with unguarded.
        for universe,mode,base in [("examples","price_only",{}),
                                   ("quality","announcement_approximate",{"hybrid":True})]:
            for guard in (False,True):
                jobs.append((universe,mode,"guard15" if guard else "control15",start,end,{**base,"regime_guard":guard}))
    for guard in (False,True):
        jobs.append(("quality","strict","guard15" if guard else "control15",START,END,{"hybrid":True,"regime_guard":guard}))
    # Size comparison changes only the capital budget, not price triggers.
    for cap in (.15,.25):
        for mode in ("price_only","announcement_approximate"):
            jobs.append(("examples",mode,f"size{cap:.2f}",START,END,
                {"max_name_weight":cap,"max_sector_weight":.50,"max_gross":.90}))
    atomic_json(ROOT/"regime-followup-contract.json",{
        "status":"Post-discovery exploratory improvement; not untouched out-of-sample validation",
        "motivation":"Counterexamples lost money on falling channels; test pausing additions when 60-day mean falls >8% over 60 sessions or 252-day floor falls >10% over 63 sessions.",
        "risk":"Single-name weighted-cost stop15%; same filled three-tranche ladder; no leverage.","jobs":jobs})
    with ProcessPoolExecutor(max_workers=3) as executor:
        futures=[executor.submit(one,job) for job in jobs]
        results=[future.result() for future in futures]
    pd.DataFrame(results).to_csv(ROOT/"regime-followup.csv",index=False)


if __name__=="__main__":
    main()
