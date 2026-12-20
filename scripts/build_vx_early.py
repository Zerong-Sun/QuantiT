"""Separate CFE VX 2009–12 archive for a backwards transfer check.

Run with python -m scripts.build_vx_early. Only the independent vx-early.sqlite3
is written. The 2013 F/G/H contract files cover the deferred legs in late 2012.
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
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from quantit.research.futures_data import BASE, DEFAULT_DB, ROLL_DAYS, _curve, _download

OUTPUT = DEFAULT_DB.with_name("vx-early.sqlite3")
SOURCE = "https://www.cboe.com/markets/us/futures/market-statistics/historical-data/settlement-archive"
ARCHIVE = "https://cdn.cboe.com/resources/futures/archive/volume-and-price/"
CODES = "FGHJKMNQUVXZ"
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def _day(value):
    return datetime.strptime(value, "%m/%d/%Y").date().isoformat()


def _parse(file, payload):
    code, yy = file[4], file[5:7]
    month = CODES.index(code)
    label = f"{code} ({MONTHS[month]} {yy})"
    records = list(csv.DictReader(io.StringIO(payload.decode("utf-8-sig"))))
    # Full official archives include the expiration day's final settlement.
    expiry = _day(records[-1]["Trade Date"])
    if not expiry.startswith(f"20{yy}-{month + 1:02d}-") or not 13 <= int(expiry[-2:]) <= 22:
        raise ValueError(f"Inconsistent expiry {file} {expiry}")
    quotes = []
    previous = ""
    for row in records:
        day = _day(row["Trade Date"])
        if day <= previous or row["Futures"] != label:
            raise ValueError(f"Unexpected contract or session in {file} on {day}")
        previous = day
        if not "2009" <= day < "2013":
            continue
        px, change = float(row["Settle"]), float(row["Change"])
        volume, oi = int(row["Total Volume"]), int(row["Open Interest"])
        if not math.isfinite(px) or not math.isfinite(change) or min(volume, oi, px) < 0:
            raise ValueError(f"Invalid quote {file} on {day}")
        # Omit zero placeholders in the illiquid back months, never fill forward.
        if px > 0:
            quotes.append((day, expiry, px, volume, oi, change))
    return expiry, quotes


def build(*, offline=False):
    names = [
        f"CFE_{code}{year:02d}_VX.csv"
        for year in range(9, 14) for code in (CODES if year < 13 else CODES[:3])
    ]
    urls = {name: ARCHIVE + name for name in names}
    urls["cfevoloi.csv"] = BASE + "cfevoloi.csv"
    if offline:
        with closing(sqlite3.connect(OUTPUT.as_uri() + "?mode=ro", uri=True)) as db:
            files = {}
            for name, payload, digest in db.execute("SELECT file, data, sha256 FROM sources"):
                if hashlib.sha256(payload).hexdigest() != digest:
                    raise ValueError(f"Invalid cached file {name}")
                files[name] = payload
    else:
        with ThreadPoolExecutor(max_workers=4) as pool:
            files = dict(zip(urls, pool.map(_download, urls.values())))
    months, quotes = [], []
    for name in names:
        expiry, rows = _parse(name, files[name])
        months.append(expiry)
        quotes.extend(rows)

    volume = csv.reader(io.StringIO(files["cfevoloi.csv"].decode("utf-8-sig")))
    next(volume)
    if next(volume)[1] != "VOLATILITY INDEX VOLUME":
        raise ValueError("CFE volume schema changed")
    calendar = sorted(
        _day(row[0]) for row in volume
        if row and row[1] and int(row[1]) > 0 and "2009" <= _day(row[0]) < "2013"
    )
    if len(calendar) != 1006 or calendar != sorted({row[0] for row in quotes}):
        raise ValueError("Incomplete 2009-2012 VX calendar")
    curve = _curve(months, quotes, calendar)
    digests = [(name, urls[name], hashlib.sha256(files[name]).hexdigest()) for name in urls]
    info = {
        "source": SOURCE, "start": calendar[0], "end": calendar[-1], "sessions": len(calendar),
        "rolls": int(curve["roll"].sum()), "roll_days": ROLL_DAYS, "rows": len(quotes),
        "contracts": len(months), "change_mismatches": int(curve["change_mismatch"].sum()),
        "sha256": hashlib.sha256(json.dumps(digests).encode()).hexdigest(),
        "built_utc": datetime.now(timezone.utc).isoformat(),
    }

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUTPUT.parent) as folder:
        tmp = Path(folder) / OUTPUT.name
        with closing(sqlite3.connect(tmp)) as db, db:
            db.execute("CREATE TABLE sources (file TEXT PRIMARY KEY, url TEXT, sha256 TEXT, data BLOB)")
            db.executemany("INSERT INTO sources VALUES (?,?,?,?)", [
                (*row, files[row[0]]) for row in digests
            ])
            db.execute("""CREATE TABLE quotes (date TEXT, contract TEXT, settle REAL,
                          volume INTEGER, open_interest INTEGER, reported_change REAL,
                          PRIMARY KEY(date, contract)) WITHOUT ROWID""")
            db.executemany("INSERT INTO quotes VALUES (?,?,?,?,?,?)", quotes)
            curve.to_sql("curve", db, index=False)
            db.execute("CREATE UNIQUE INDEX curve_date ON curve(date)")
            db.execute("CREATE TABLE metadata (info TEXT)")
            db.execute("INSERT INTO metadata VALUES (?)", (json.dumps(info),))
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("Invalid VX archive")
        tmp.replace(OUTPUT)
    return info


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true")
    print(json.dumps(build(offline=parser.parse_args().offline), indent=2))
