"""CFE monthly VX settlement archive and an unlevered, self-financing roll series.

Use ret for returns, never settle.pct_change(). Today's contract is held from
today's settlement until the next settlement. Signals observed after today's
settlement can first trade at the *next* settlement.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import sqlite3
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests

DEFAULT_DB = Path.home() / ".quantit/strategy-lab/futures.sqlite3"
SOURCE = "https://www.cboe.com/markets/us/futures/market-statistics/historical-data/futures"
CATALOG = "https://www-api.cboe.com/us/futures/market_statistics/historical_data/product/list/VX/"
BASE = "https://cdn.cboe.com/data/us/futures/market_statistics/historical_data/"
FIRST = "2013-05-20"  # The earlier CFE rows contain zero placeholders for Settle.
ROLL_DAYS = 7
# CFE filing SR-CFE-2015-005 assigns Friday's shortened session to Monday.
NON_SETTLEMENTS = {"2015-04-03"}


def _months(payload: bytes) -> list[str]:
    contracts = sorted(
        row["expire_date"]
        for year in json.loads(payload).values()
        for row in year
        if row["duration_type"] == "M" and row["futures_root"] == "VX"
    )
    months = [date.fromisoformat(s) for s in contracts]
    serials = [d.year * 12 + d.month for d in months]
    if not months or months[0].isoformat()[:7] > FIRST[:7] or any(
        b - a != 1 for a, b in zip(serials, serials[1:])
    ):
        raise ValueError("Expected one VX expiration per calendar month")
    return contracts


def _read_contract(expiry: str, payload: bytes, cutoff: str) -> list[tuple]:
    month = date.fromisoformat(expiry).month
    abbr = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()[month - 1]
    expected = f"{'FGHJKMNQUVXZ'[month - 1]} ({abbr} {expiry[:4]})"
    rows = []
    for row in csv.DictReader(io.StringIO(payload.decode("utf-8-sig"))):
        day = date.fromisoformat(row["Trade Date"]).isoformat()
        if day > expiry or row["Futures"] != expected or (rows and day <= rows[-1][0]):
            raise ValueError(f"Wrong or unordered VX contract {expiry} on {day}")
        if day > cutoff:
            continue
        px, change = float(row["Settle"]), float(row["Change"])
        vol, oi = int(row["Total Volume"]), int(row["Open Interest"])
        if (
            not math.isfinite(px) or not math.isfinite(change) or min(vol, oi, px) < 0
            or (day >= FIRST and px == 0 and vol > 0)
        ):
            raise ValueError(f"Invalid VX quote {expiry} on {day}")
        rows.append((day, expiry, px, vol, oi, change))
    if not rows or (expiry <= cutoff and rows[-1][0] != expiry):
        raise ValueError(f"Missing VX contract or final settlement {expiry}")
    return rows


def _sessions(volume: bytes, observed: set[str], cutoff: str) -> list[str]:
    # The CFE all-products file can lag the per-expiry data by one business day.
    reader = csv.reader(io.StringIO(volume.decode("utf-8-sig")))
    next(reader)
    if next(reader)[:2] != ["Date", "VOLATILITY INDEX VOLUME"]:
        raise ValueError("CFE volume schema changed")
    expected = set()
    for row in reader:
        if row and row[1] and int(row[1]) > 0:
            day = datetime.strptime(row[0], "%m/%d/%Y").date().isoformat()
            if FIRST <= day <= cutoff:
                expected.add(day)
    actual = {day for day in observed if FIRST <= day <= cutoff} - NON_SETTLEMENTS
    if not expected or min(expected) != FIRST or not actual:
        raise ValueError("Incomplete CFE history")
    holes = expected - actual
    extra = actual - expected
    if holes or (extra and (min(extra) <= max(expected) or len(extra) > 1)):
        raise ValueError(f"CFE session mismatch, missing={sorted(holes)}, extra={sorted(extra)}")
    return sorted(actual)


def _curve(months: list[str], rows: list[tuple], sessions: list[str]) -> pd.DataFrame:
    prices = {(day, expiry): (px, vol, change) for day, expiry, px, vol, _, change in rows}
    result = []
    i = 0
    for day in sessions:
        today = date.fromisoformat(day)
        while i < len(months) and (date.fromisoformat(months[i]) - today).days <= ROLL_DAYS:
            i += 1
        if i + 2 >= len(months):
            raise ValueError(f"Not enough VX expirations on {day}")
        front, second, third = months[i:i + 3]
        prior = result[-1] if result else None
        held = prior["contract"] if prior else front
        for expiry in {front, second, third, held}:
            if (day, expiry) not in prices or prices[day, expiry][1] <= 0:
                raise ValueError(f"Missing VX quote or volume on {day} for {expiry}")
        settle, volume, _ = prices[day, front]
        exit_px, _, change = prices[day, held]
        result.append({
            "date": day, "contract": front, "days": (date.fromisoformat(front) - today).days,
            "settle": settle, "volume": volume, "second_contract": second, "third_contract": third,
            "second": prices[day, second][0], "third": prices[day, third][0],
            "roll": held != front, "exit_settle": exit_px,
            "ret": exit_px / prior["settle"] - 1 if prior else None,
            "change_mismatch": bool(prior and abs(exit_px - prior["settle"] - change) > 0.00015),
        })
    return pd.DataFrame(result)


def _download(url: str) -> bytes:
    for attempt in range(3):
        try:
            response = requests.get(url, timeout=25)
            response.raise_for_status()
            return response.content
        except requests.RequestException:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def build_vx(path: Path = DEFAULT_DB, *, offline: bool = False, refresh_all: bool = False) -> dict:
    """Refresh active contracts and publish a validated, atomic SQLite snapshot."""
    path = Path(path).expanduser()
    cache = path.parent / "vx"
    cache.mkdir(parents=True, exist_ok=True)
    chicago = datetime.now(ZoneInfo("America/Chicago"))
    cutoff = (chicago.date() - timedelta(days=int(chicago.hour < 16))).isoformat()
    if offline and (cache / "asof.txt").exists():
        # A snapshot taken before expiry has no final settlement even if rebuilt later.
        cutoff = min(cutoff, date.fromisoformat((cache / "asof.txt").read_text()).isoformat())

    def fetch(name: str, url: str, finalized: bool = False) -> bytes:
        file = cache / name
        if offline or (finalized and not refresh_all and file.exists()):
            return file.read_bytes()
        return _download(url)

    catalog = fetch("VX.json", CATALOG)
    vol_url = BASE + "cfevoloi.csv"
    volume = fetch("cfevoloi.csv", vol_url)
    months = _months(catalog)
    files = {"VX.json": (CATALOG, catalog), "cfevoloi.csv": (vol_url, volume)}

    def monthly(expiry: str):
        name = expiry + ".csv"
        url = BASE + "VX/VX_" + name
        payload = fetch(name, url, expiry < cutoff)
        try:
            rows = _read_contract(expiry, payload, cutoff)
        except (ValueError, KeyError):
            # The cached file of a just-expired contract may predate expiration.
            if offline or refresh_all or expiry >= cutoff:
                raise
            payload = _download(url)
            rows = _read_contract(expiry, payload, cutoff)
        return name, url, payload, rows

    quotes = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for name, url, payload, rows in pool.map(monthly, months):
            files[name] = (url, payload)
            quotes.extend(rows)
    sessions = _sessions(volume, {r[0] for r in quotes}, cutoff)
    curve = _curve(months, quotes, sessions)
    manifest = [(name, url, hashlib.sha256(raw).hexdigest()) for name, (url, raw) in files.items()]
    info = {
        "source": SOURCE, "catalog": CATALOG, "contracts": len(months), "rows": len(quotes),
        "start": sessions[0], "end": sessions[-1], "sessions": len(sessions),
        "rolls": int(curve["roll"].sum()), "roll_days": ROLL_DAYS,
        "change_mismatches": int(curve["change_mismatch"].sum()),
        "zero_settles": sum(r[2] == 0 for r in quotes),
        "sha256": hashlib.sha256(json.dumps(manifest).encode()).hexdigest(),
        "built_utc": datetime.now(timezone.utc).isoformat(),
    }
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        tmp = Path(folder) / path.name
        with closing(sqlite3.connect(tmp)) as db, db:
            db.execute("CREATE TABLE sources (file TEXT PRIMARY KEY, url TEXT, sha256 TEXT)")
            db.executemany("INSERT INTO sources VALUES (?, ?, ?)", manifest)
            db.execute("""CREATE TABLE quotes (date TEXT, contract TEXT, settle REAL,
                          volume INTEGER, open_interest INTEGER, reported_change REAL,
                          PRIMARY KEY(date, contract)) WITHOUT ROWID""")
            db.executemany("INSERT INTO quotes VALUES (?, ?, ?, ?, ?, ?)", quotes)
            curve.to_sql("curve", db, index=False)
            db.execute("CREATE UNIQUE INDEX curve_date ON curve(date)")
            db.execute("CREATE TABLE metadata (info TEXT)")
            db.execute("INSERT INTO metadata VALUES (?)", (json.dumps(info),))
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("VX SQLite integrity check failed")
        if path.exists() and vx_info(path)["end"] > info["end"]:
            raise ValueError("Refusing to shorten the VX snapshot")
        if not offline:
            for name, (_, raw) in files.items():
                staged = Path(folder) / name
                staged.write_bytes(raw)
                staged.replace(cache / name)
            cutoff_file = Path(folder) / "asof.txt"
            cutoff_file.write_text(cutoff)
            cutoff_file.replace(cache / cutoff_file.name)
        tmp.replace(path)
    return info


def vx_info(path: Path = DEFAULT_DB) -> dict:
    with closing(sqlite3.connect(Path(path).expanduser().resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return json.loads(db.execute("SELECT info FROM metadata").fetchone()[0])


def load_vx(path: Path = DEFAULT_DB) -> pd.DataFrame:
    """Read the complete series including the last session, without a forward label."""
    with closing(sqlite3.connect(Path(path).expanduser().resolve().as_uri() + "?mode=ro", uri=True)) as db:
        frame = pd.read_sql_query("SELECT * FROM curve ORDER BY date", db, parse_dates=["date"], index_col="date")
    return frame.astype({"roll": bool, "change_mismatch": bool})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", type=Path, default=DEFAULT_DB)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true")
    mode.add_argument("--refresh-all", action="store_true")
    print(json.dumps(build_vx(**vars(parser.parse_args())), indent=2))
