"""Two manually verified original annual vintages, confined to research.

Page numbers are PDF pages (one-based). Inputs come from the original filings,
not from moving vendor update timestamps. Original and later vendor versions
coexist; later versions take effect only on their later available dates.
"""
import hashlib
import json
from pathlib import Path
import pandas as pd
from quantit.data.cn_quality import atomic_json, build_panel, financial_events, yahoo_prices
from quantit.research.cn_quality_swing import range_features
from scripts.research_cn_swing import ROOT, PREVIOUS, CANDIDATES, run_one

FACTS = {
    "000333.SZ": {"file":"000333-2024.pdf", "notice":"2025-03-29",
        "pages":[9,10,136,156,157,158,295], "units":"CNY; financial tables originally CNY thousands",
        "parent":38_537_237_000., "core":35_741_418_000., "eps":5.44,"core_eps":5.04,"roe":21.29,
        "cashflow":60_511_572_000., "shares":7_655_955_883., "equity":216_750_057_000.,
        "assets":604_351_853_000.,"liabilities":376_684_462_000.,
        "prior_core":32_974_908_000.,"revenue":409_084_266_000.,"prior_revenue":373_709_804_000.},
    "600900.SS": {"file":"600900-2024.pdf", "notice":"2025-04-30",
        "pages":[2,5,6,89], "units":"CNY",
        "parent":32_496_172_808.65,"core":32_507_551_977.06,"eps":1.3281,"core_eps":1.3286,"roe":15.71,
        "cashflow":59_648_468_284.22,"shares":24_468_217_716.,"equity":210_288_410_895.97,
        "assets":566_071_979_792.34,"liabilities":344_116_086_078.58,
        "prior_core":27_508_231_223.76,"revenue":84_491_870_566.52,"prior_revenue":78_143_535_736.10},
}


def original_row(facts):
    stamp = facts["notice"] + " 00:00:00"
    return {"REPORT_DATE":"2024-12-31 00:00:00", "NOTICE_DATE":stamp,"UPDATE_DATE":stamp,
        "PARENTNETPROFIT":facts["parent"],"KCFJCXSYJLR":facts["core"],"EPSJB":facts["eps"],
        "EPSKCJB":facts["core_eps"],"ROEJQ":facts["roe"],"BPS":facts["equity"]/facts["shares"],
        "MGJYXJJE":facts["cashflow"]/facts["shares"],"ZCFZL":100*facts["liabilities"]/facts["assets"],
        "KCFJCXSYJLRTZ":100*(facts["core"]/facts["prior_core"]-1),
        "TOTALOPERATEREVETZ":100*(facts["revenue"]/facts["prior_revenue"]-1)}


def main():
    manifest=json.loads((PREVIOUS/"source-manifest.json").read_text())
    source=Path.home()/".quantit/cn_quality/snapshots"/manifest["snapshot"] /"source"
    out=ROOT/"archive_partial"/"panels";out.mkdir(parents=True,exist_ok=True)
    sources={v["name"]:v for v in json.loads((ROOT/"archives/sources.json").read_text())}
    audit=[];coverage={}
    for symbol,meta in CANDIDATES.items():
        if symbol not in FACTS:
            frame=pd.read_parquet(ROOT/"strict/panels"/f"{symbol}.parquet")
        else:
            fact=FACTS[symbol];raw=(ROOT/"archives"/fact["file"]).read_bytes()
            witness=sources[Path(fact["file"]).stem]
            assert hashlib.sha256(raw).hexdigest()==witness["sha256"]
            rows=json.loads((source/f"{symbol}-financial.json").read_text())["result"]["data"]
            original=original_row(fact)
            latest=next(r for r in rows if r["REPORT_DATE"].startswith("2024-12-31"))
            audit.append({"symbol":symbol,"source":witness,"original_facts":fact,"original_row":original,
                "vendor_difference":{k:latest.get(k)-v for k,v in original.items() if isinstance(v,(int,float)) and latest.get(k) is not None}})
            prices=yahoo_prices(json.loads((source/f"{symbol}-prices.json").read_text()))
            events=financial_events(rows+[original],meta["model"])
            assert pd.Timestamp(fact["notice"])+pd.Timedelta(days=1) in events.index
            frame=range_features(build_panel(prices,events,meta["model"]))
        frame.to_parquet(out/f"{symbol}.parquet")
        coverage[symbol]=(frame.financial_fresh & frame.discount.notna() & frame.price_valid).loc["2025-10-24":"2026-10-23"]
    atomic_json(ROOT/"archives/verified-original-vintages.json",audit)
    atomic_json(ROOT/"archives/recovery-coverage.json",{
        "verified_company_annual_periods":2,"companies":list(FACTS),
        "remaining_pool_companies_without_manual_original_recovery":22,
        "annual_valuation_coverage":float(pd.DataFrame(coverage).mean(axis=1).mean()),
        "status":"Partial archival recovery only; not a complete point-in-time database. Other financial periods keep conservative vendor dates."})
    results=[run_one("archive_partial",name) for name in ("baseline","range_bounce","range_hybrid")]
    pd.DataFrame(results).to_csv(ROOT/"archival-retest.csv",index=False)


if __name__=="__main__":
    main()
