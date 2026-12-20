"""Save candidate derivative marks separately. Never write to a broker or frozen bundle."""
from datetime import datetime, timezone
from pathlib import Path
import json
import sqlite3

import pandas as pd
from quantit.markets.assets import asset_class
from quantit.paper.history_data import atomic_json, digest


def audit(root):
    import akshare as ak
    run = root / "recovery" / "candidates" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run.mkdir(parents=True)
    with sqlite3.connect(f"file:{root/'paper.db'}?mode=ro",uri=True) as db:
        positions = db.execute("""SELECT p.market_id,p.symbol,min(r.day) FROM positions p
            JOIN recovery_days r ON p.market_id=r.market_id WHERE r.status='blocked'
            AND p.quantity>0 GROUP BY p.market_id,p.symbol""").fetchall()
    rows = []
    for book, symbol, date in positions:
        venue = book.split("_")[0]
        kind = asset_class(venue,symbol)
        if kind not in {"option","warrant"}:
            continue
        result = dict(book=book, symbol=symbol, day=date, status="unverified")
        try:
            if kind == "warrant":
                data = ak.stock_hk_daily(symbol=symbol.split(".")[0],adjust="").set_index("date")
                result["source"] = "Sina unadjusted"
            else:
                data = pd.read_parquet(root/"cache"/f"{symbol}_1d.parquet")
                result["source"] = "local Parquet, provenance unverified"
            data.index = pd.DatetimeIndex(data.index).tz_localize(None).normalize()
            path = run / f"{symbol}.parquet"
            data.to_parquet(path)
            result.update(sha256=digest(path), first=str(data.index.min().date()), last=str(data.index.max().date()))
            if pd.Timestamp(date) not in data.index:
                result["status"] = "missing session"
            else:
                bar = data.loc[pd.Timestamp(date)]
                if not 0 < bar.low <= min(bar.open,bar.close) <= max(bar.open,bar.close) <= bar.high:
                    result["status"] = "inconsistent OHLC"
        except Exception as exc:
            result.update(status="unavailable",error=type(exc).__name__)
        rows.append(result)
    atomic_json(run/"audit.json",rows)
    print(run)
    print(json.dumps(rows,indent=2))


if __name__ == "__main__":
    audit(Path.home()/".quantit")
