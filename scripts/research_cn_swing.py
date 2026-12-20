"""Run the finite, prespecified range-strategy study; no production writes."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import json
import sys
import requests
import pandas as pd

from quantit.data.cn_quality import atomic_json, yahoo_prices, build_panel, financial_events
from quantit.data.cn_quality_pool import CANDIDATES
from quantit.research.cn_quality import replay
from quantit.research.cn_quality_annual import save_result
from quantit.research.cn_quality_swing import EXAMPLES, RangeSwingStrategy, range_features, amplitudes
from quantit.strategy.cn_book import CNQualityBookStrategy

ROOT = Path("research/cn-quality-swing-2026-10-25")
PREVIOUS = Path("research/cn-quality-one-year-2026-10-25")
START, END = "2025-10-24", "2026-10-23"
CASES = {
    "baseline": (False, {}),
    "sizing_only": (False, {"max_name_weight":.15, "max_sector_weight":.35, "max_gross":.90}),
    "range_direct": (True, {"entry_mode":"direct"}),
    "range_bounce": (True, {}),
    "range_hybrid": (True, {"hybrid":True}),
    "range_confirm": (True, {"add_mode":"confirm"}),
    "range_no_add": (True, {"add_mode":"none"}),
}


def fetch_example(symbol):
    dest = ROOT/"sources"
    dest.mkdir(exist_ok=True)
    for label in ("prices", "financial"):
        path = dest/f"{symbol}-{label}.json"
        if path.exists():
            continue
        if label=="financial":
            params = {"type":"RPT_F10_FINANCE_MAINFINADATA", "sty":"APP_F10_MAINFINADATA",
                "filter":f'(SECUCODE="{symbol.replace(".SS", ".SH")}")', "p":1,"ps":200,
                "sr":-1,"st":"REPORT_DATE","source":"HSF10","client":"PC"}
            r = requests.get("https://datacenter.eastmoney.com/securities/api/data/get", params=params, timeout=40)
            r.raise_for_status()
            raw = r.json()
            if not raw.get("result",{}).get("data"):
                raise ValueError(f"Missing financials: {symbol}")
        else:
            errors=[]
            for host in ("query1", "query2"):
                try:
                    r=requests.get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{symbol}",
                        params={"range":"10y","interval":"1d","events":"div,splits"},
                        headers={"User-Agent":"Mozilla/5.0"}, timeout=40)
                    r.raise_for_status();raw=r.json();yahoo_prices(raw)
                    break
                except Exception as exc:
                    errors.append(str(exc))
            else:
                raise ValueError(errors)
        atomic_json(path,raw)
    print("FETCHED",symbol,flush=True)


def prepare():
    ROOT.mkdir(parents=True, exist_ok=True)
    contract={"start":START,"end":END,"initial_cash":1_000_000,"cases":CASES,
        "user_risk":"10%-20% single-position loss from actual weighted buy cost; not portfolio drawdown",
        "range_window":252,"first_fraction":.4,"add_fractions":[.35,.25],"add_dips":[.08,.16],
        "stop_sensitivity":[.10,.15,.20],"default_stop":.20,
        "max_name":.15,"max_sector":.35,"max_gross":.90,
        "selection":"No automatic winner/promotion; all cases disclosed. Annual repeats are descriptive stability checks.",
        "historical_status":"All retrospective exploratory. Current universe selection bias. No untouched future holdout.",
        "price_only_status":"Isolates K-line rules and sizing; explicitly removes financial quality gate.",
        "execution":"next open; 100-share lots; previous-day 1% volume; directional limits; T+1; fees/slippage; no leverage",
        "production_modified":False}
    if not (ROOT/"experiment-contract.json").exists():
        atomic_json(ROOT/"experiment-contract.json",contract)
    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(fetch_example,EXAMPLES))
    modes={}
    for mode in ("strict","announcement_approximate"):
        modes[mode]={p.stem:range_features(pd.read_parquet(p).loc[:END])
            for p in (PREVIOUS/mode/"panels").glob("*.parquet") if p.stem in CANDIDATES}
        for symbol,meta in EXAMPLES.items():
            prices=yahoo_prices(json.loads((ROOT/"sources"/f"{symbol}-prices.json").read_text())).loc[:END]
            rows=json.loads((ROOT/"sources"/f"{symbol}-financial.json").read_text())["result"]["data"]
            if mode=="announcement_approximate":
                rows=[dict(r,UPDATE_DATE=r["NOTICE_DATE"]) for r in rows]
            modes[mode][symbol]=range_features(build_panel(prices,financial_events(rows,meta["model"]),meta["model"]))
        dest=ROOT/mode/"panels";dest.mkdir(parents=True,exist_ok=True)
        for s,f in modes[mode].items():
            f.to_parquet(dest/f"{s}.parquet")
    atomic_json(ROOT/"source-hashes.json",{str(p):hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (ROOT/"sources").glob("*.json")})
    atomic_json(ROOT/"original-source-manifest.json",json.loads((PREVIOUS/"source-manifest.json").read_text()))
    for years in (1,5):
        start=START if years==1 else "2021-10-25"
        pd.DataFrame(amplitudes(modes["strict"],start,END)).to_csv(ROOT/f"amplitudes-{years}y.csv",index=False)
    audit=[]
    for s in EXAMPLES:
        for mode in modes:
            f=modes[mode][s].loc[START:END]
            audit.append({"symbol":s,"mode":mode,"sessions":len(f),"quality_fraction":float(f.quality_ok.mean()),
                "fresh_fraction":float(f.financial_fresh.mean()),"last_reason":f.quality_reason.iloc[-1]})
    atomic_json(ROOT/"example-financial-audit.json",audit)
    print("PREPARED",flush=True)


def run_one(mode, case, start=START, end=END, universe="quality", stop=.20, cost=1., window=252):
    source="announcement_approximate" if mode=="price_only" else mode
    names=list(CANDIDATES) if universe=="quality" else list(EXAMPLES)
    panels={s:pd.read_parquet(ROOT/source/"panels"/f"{s}.parquet") for s in names}
    if window!=252:
        panels={s:range_features(f,window) for s,f in panels.items()}
    frames={s:f.loc[pd.Timestamp(start)-pd.Timedelta(days=600):end] for s,f in panels.items()}
    is_range, options=CASES[case]
    options=dict(options)
    if is_range:
        options.update(universe=names,require_quality=mode!="price_only",stop_loss=stop)
    key=f"{universe}/{mode}/{start}_{end}/{case}-stop{stop:.2f}-cost{cost:.0f}-window{window}"
    result=replay(frames,start,end,params=options,record_details=True,cost_multiplier=cost,
        strategy_class=RangeSwingStrategy if is_range else CNQualityBookStrategy)
    save_result(ROOT/"runs"/key,result)
    p=pd.DataFrame(result["daily_positions"])
    m={**result["metrics"],"mode":mode,"case":case,"universe":universe,"start":start,"end":end,
       "stop":stop,"cost":cost,"window":window,"path":key,
       "worst_position_float":float(p.floating_return.min()) if not p.empty else 0,
       "position_days_below_stop":int(p.floating_return.lt(-stop).sum()) if not p.empty else 0}
    atomic_json(ROOT/"runs"/key/"summary.json",m)
    print(json.dumps(m,ensure_ascii=False),flush=True)
    return m


def run():
    from concurrent.futures import ProcessPoolExecutor, as_completed
    jobs=[]
    for mode in ("strict","announcement_approximate"):
        jobs.extend((mode,c) for c in CASES)
    jobs.extend(("price_only",c) for c in CASES if CASES[c][0] and c!="range_hybrid")
    # Diagnose whether the user's examples behave differently from the quality basket.
    for mode in ("announcement_approximate","price_only"):
        for c in ("range_direct","range_bounce","range_confirm"):
            jobs.append((mode,c,START,END,"examples"))
    # Independent years of the same rule, without retuning to those outcomes.
    for year in range(2021,2025):
        start,end=f"{year}-10-24",f"{year+1}-10-23"
        for universe in ("quality","examples"):
            for mode in ("announcement_approximate","price_only"):
                jobs.append((mode,"range_bounce",start,end,universe))
    for stop in (.10,.15):
        for universe in ("quality","examples"):
            jobs.append(("price_only","range_bounce",START,END,universe,stop))
    for universe in ("quality","examples"):
        jobs.append(("price_only","range_bounce",START,END,universe,.20,2.))
        jobs.append(("announcement_approximate","range_bounce",START,END,universe,.20,2.))
        for window in (126,504):
            jobs.append(("price_only","range_bounce",START,END,universe,.20,1.,window))
    results=[]
    with ProcessPoolExecutor(max_workers=3) as executor:
        pending={executor.submit(run_one,*job):job for job in jobs}
        for future in as_completed(pending):
            results.append(future.result())
    pd.DataFrame(results).sort_values(["start","universe","mode","case","stop","cost","window"]).to_csv(ROOT/"comparison.csv",index=False)
    print("FINISHED",len(results),flush=True)


if __name__=="__main__":
    prepare() if sys.argv[-1]=="prepare" else run()
