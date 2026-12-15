"""Snapshot research inputs away from the running terminal. No brokerage writes."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import json
import time

import pandas as pd
import requests

from quantit.research.us_returns import download_actions
from quantit.data.daily_store import DailyStore, clean, sina

ROOT = Path.home() / ".quantit" / "research" / "factor_lab"
FRENCH = ["49_Industry_Portfolios", "F-F_Research_Data_5_Factors_2x3", "F-F_Momentum_Factor",
          "Asia_Pacific_ex_Japan_5_Factors", "Asia_Pacific_ex_Japan_MOM_Factor", "25_Portfolios_BEME_OP_5x5"]


def prepare(root=ROOT):
    root.mkdir(parents=True, exist_ok=True)
    for name in FRENCH:
        file = root / (name + ".zip")
        if not file.exists():
            r = requests.get("https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/" +
                             name + "_CSV.zip", timeout=30)
            r.raise_for_status()
            file.write_bytes(r.content)
    store = DailyStore()
    with closing(store.connect()) as db:
        universe = db.execute("""SELECT DISTINCT venue,symbol FROM coverage WHERE
            (venue='hk' AND source='腾讯') OR (venue IN ('us','cn') AND source='新浪')
            ORDER BY venue,symbol""").fetchall()
    universe = [(v, s) for v, s in universe
                if s not in {'SPY','QQQ','2800.HK','2828.HK','3033.HK','3067.HK'}
                and (v != 'cn' or s.startswith(('00','30','60','68')))]
    # Block changed its ticker on 2025-01-21. Archive both source files.
    successor = root/"block_XYZ.parquet"
    if ("us", "SQ") in universe and not successor.exists():
        clean(sina("us", "XYZ"), "us").loc["2025-01-21":"2026-12-15"].to_parquet(successor)

    if ("us", "SQ") in universe:
        download_actions(root, "XYZ")

    def get(key):
        v, s = key
        if v == "us":
            download_actions(root,s)
        file = root / f"{v}_{s}.parquet"
        if not file.exists():
            for attempt in range(2):
                try:
                    frame = clean(sina(v, s), v) if v == 'hk' else store.read(v,s,source='新浪')
                    frame.loc['2013-01-01':'2026-12-15'].to_parquet(file)
                    break
                except Exception as exc:
                    if attempt:
                        return dict(venue=v, symbol=s, error=str(exc)[:140])
                    time.sleep(1)
        frame = pd.read_parquet(file)
        return dict(venue=v, symbol=s, n=len(frame), first=str(frame.index.min().date()),
                    last=str(frame.index.max().date()))
    with ThreadPoolExecutor(3) as pool:
        records = list(pool.map(get, universe))
    (root / "manifest.json").write_text(json.dumps(records, indent=2, ensure_ascii=False))
    print(pd.DataFrame(records).groupby("venue").n.describe())
    print([r for r in records if "error" in r])


if __name__ == "__main__":
    prepare()
