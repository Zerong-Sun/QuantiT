"""Refresh the fixed 167-name research panel independently of the 2026 archive."""
from concurrent.futures import ThreadPoolExecutor
import json
import shutil
import time

import pandas as pd

from quantit.data.daily_store import clean, sina
from quantit.research.us_returns import adjusted, download_actions
from scripts.prepare_factor_lab import ROOT


def prepare():
    # Only completed sessions. Use the prior calendar day in each exchange's time zone.
    now = pd.Timestamp.now(tz="Asia/Shanghai")
    dest = ROOT / "forward" / now.strftime("%Y%m%d-%H%M%S")
    dest.mkdir(parents=True)
    records = [r for r in json.loads((ROOT/"manifest.json").read_text())
               if r["venue"] in ("us","hk") and "error" not in r]

    def fetch(row):
        v, symbol = row["venue"], row["symbol"]
        name = f"{v}_{symbol}.parquet"
        if symbol in ("ROKU","SQ"):
            shutil.copyfile(ROOT/name,dest/name)
            shutil.copyfile(ROOT/f"actions_{symbol}.json",dest/f"actions_{symbol}.json")
            if symbol=="ROKU":
                return
            symbol="XYZ"
            name="block_XYZ.parquet"
        end=now.tz_convert("America/New_York" if v=="us" else "Asia/Hong_Kong").date()-pd.Timedelta(days=1)
        for attempt in range(3):
            try:
                df=clean(sina(v,symbol),v).loc["2013":str(end)]
                if df.empty or not df.index.is_unique or (pd.Timestamp(end)-df.index[-1]).days>7:
                    raise ValueError(f"Stale or missing {symbol}")
                if v=="us":
                    download_actions(dest,symbol)
                    if symbol=="XYZ":
                        df=df.loc["2025-01-21":]
                        if json.loads((dest/"actions_XYZ.json").read_text())!=json.loads((ROOT/"actions_XYZ.json").read_text()):
                            raise ValueError("Review Block corporate actions before joining SQ")
                df.to_parquet(dest/name)
                return
            except Exception:
                if attempt==2:
                    raise
                time.sleep(2)
    print(dest,flush=True)
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(fetch,records))
    for venue in ("us","hk"):
        columns={}
        for row in records:
            if row["venue"]!=venue:
                continue
            symbol=row["symbol"]
            df=pd.read_parquet(dest/f"{venue}_{symbol}.parquet")
            if symbol=="SQ":
                df=pd.concat([df,pd.read_parquet(dest/"block_XYZ.parquet")],verify_integrity=True)
            if venue=="us":
                df=adjusted(dest,symbol,df)
            columns[symbol]=df.open.where(df.volume>0)
            row.update(first=str(df.index[0].date()),last=str(df.index[-1].date()),n=len(df))
        prices=pd.DataFrame(columns).sort_index().loc["2026-12":]
        prices.to_csv(dest/f"{venue}_opens.csv",index_label="date")
        print(venue,prices.shape,prices.index[-1],flush=True)
    (dest/"manifest.json").write_text(json.dumps(records,indent=2))
    return dest


if __name__=="__main__":
    prepare()
