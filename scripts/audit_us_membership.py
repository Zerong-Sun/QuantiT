"""US index coverage audit. Never infer delisting returns from index deletions."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
from bisect import bisect_right
from datetime import date, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import quote

import requests

ROOT = Path.home() / ".quantit/research/factor_lab"
COMMIT = "a2430f2af0c79ddf0748e91de11bdeb1616ab5a7"
SOURCE = f"https://raw.githubusercontent.com/fja05680/sp500/{COMMIT}/"
FILES = {
    "sp500_history.csv": (
        "S&P 500 Historical Components & Changes (Updated).csv",
        "36326709d46d6cd25834de5df457b16f5f96fad3a06b9beac28f7b88aa0b0d54",
    ),
    "sp500_latest.csv": (
        "sp500.csv",
        "e06b473e4679074b2aaa49da67dfc154338b466ca66102935d93486c34e16883",
    ),
}
EXTRA_SNAPSHOTS = {
    "2026-09-05": (
        "3b2bb60e6269439cd75541eded6281c48e7681d1",
        "e06b473e4679074b2aaa49da67dfc154338b466ca66102935d93486c34e16883",
    ),
    "2026-09-21": (
        "05a928d03abe805698f08446c355c3718c2d55dd",
        "8e8c5a9aa27079a1feb6f92f9d56c5ad7a2084263a66d4191c54705a5b77c2ed",
    ),
    "2026-10-28": (
        "e361f7f69cf67756aa1ff904a86d4be53f0d3351",
        "941ec91edb922f802b7b9c14a4a006ac65606f74a2882ea57cabd5e0ff825ebc",
    ),
    "2026-11-05": (
        "05c998c3e714b8dc9b621239bbdef92bccefc376",
        "5307d7ebfe868913b59c53463993b4ce4544a9bd031cf9d4fe4f093d743c4995",
    ),
}
AS_OF = date(2026, 11, 30)
START = date(2013, 1, 1)
END = date(2026, 12, 1)


def download(path, url, offline=False, expected=None):
    if path.exists():
        data = path.read_bytes()
    else:
        if offline:
            raise FileNotFoundError(path)
        response = requests.get(
            url, timeout=90, headers={"User-Agent": "QuantiT/1.0 academic financial research"}
        )
        response.raise_for_status()
        data = response.content
    if expected and hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"Source hash mismatch: {path.name}")
    if path.suffix == ".json":
        json.loads(data)
    if not path.exists():
        with NamedTemporaryFile("wb", dir=path.parent, delete=False) as temp:
            temp.write(data)
        os.replace(temp.name, path)
    return data


def load_history(folder, offline):
    for file, (name, digest) in FILES.items():
        download(folder / file, SOURCE + quote(name), offline, digest)
    with (folder / "sp500_history.csv").open() as source:
        records = [
            (date.fromisoformat(row["date"]), set(row["tickers"].split(",")))
            for row in csv.DictReader(source)
        ]
    with (folder / "sp500_latest.csv").open() as source:
        latest = {row["Symbol"] for row in csv.DictReader(source)}
    if records[-1][1] != latest or any(a[0] >= b[0] for a, b in zip(records, records[1:])):
        raise ValueError("Unordered source or inconsistent final membership")
    for day, (sha, digest) in EXTRA_SNAPSHOTS.items():
        path = folder / f"sp500_addition_{day}.csv"
        download(
            path,
            f"https://raw.githubusercontent.com/datasets/s-and-p-500-companies/{sha}/data/constituents.csv",
            offline,
            digest,
        )
        with path.open() as source:
            rows = list(csv.DictReader(source))
        members = {row["Symbol"] for row in rows}
        if len(members) != 503 or any(row["Date added"] > day for row in rows):
            raise ValueError(f"Invalid or premature additions on {day}")
        if day == "2026-09-05" and members != latest:
            raise ValueError("Inconsistent overlap between datasets")
        records.append((date.fromisoformat(day), members))
    return records


def aliases(members, day):
    # Old privately acquired Dell shares were extinguished before the current DELL listing.
    mapping = {"FB": "META", "XYZ": "SQ", "UTX": "RTX"}
    return {mapping.get(s, s): s for s in members if not (s == "DELL" and day < date(2018, 12, 28))}


def monthly(records, symbols, start=START, end=END, asof=AS_OF):
    snapshots = [d for d, _ in records]
    month = start
    while month <= end:
        prev = month - timedelta(days=1)
        pos = bisect_right(snapshots, prev) - 1
        if pos < 0 or prev > asof:
            yield month, {}, None, None
        else:
            observed, members = records[pos]
            current = aliases(members, prev)
            yield month, {s: int(s in current) for s in symbols}, observed, members
        month = (month + timedelta(days=32)).replace(day=1)


def save_csv(path, fields, rows):
    with NamedTemporaryFile("w", dir=path.parent, newline="", delete=False) as temp:
        writer = csv.DictWriter(temp, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    os.replace(temp.name, path)


def membership(root, offline):
    folder = root / "validation"
    folder.mkdir(exist_ok=True)
    records = load_history(folder, offline)
    symbols = sorted(
        r["symbol"]
        for r in json.loads((root / "manifest.json").read_text())
        if r["venue"] == "us" and not r.get("error")
    )
    if not symbols or len(set(symbols)) != len(symbols):
        raise ValueError("Missing or duplicate panel identifiers")
    snapshots = list(monthly(records, symbols))
    save_csv(
        folder / "us_members.csv",
        ["month", *symbols],
        [dict(month=d.strftime("%Y-%m"), **row) for d, row, _, _ in snapshots],
    )
    return records, symbols, snapshots


# CIKs from SEC submissions, reviewed individually. Not an exhaustive issuer database.
ISSUERS = dict(
    TWTR=1418091,
    ATVI=718877,
    SIVB=719739,
    PXD=1038357,
    HES=4447,
    K=55067,
    ANSS=1013462,
    DFS=1393612,
    JNPR=1043604,
    MRO=101778,
    CTXS=877890,
    XLNX=743988,
    ALXN=899866,
    CERN=804753,
    ABMD=815094,
    VAR=203527,
    MXIM=743316,
    INFO=1598014,
    LLL=1056239,
    MON=1110783,
    RTN=1047122,
    CELG=816284,
    TIF=98246,
    CTRA=858470,
    PARA=813828,
    WBA=1618921,
    IPG=51644,
    KSU=54480,
    NLSN=1492633,
)


def fetch_bars(folder, symbol, offline):
    # Decode only the data string with the installed library's static decoder.
    import pandas as pd
    import py_mini_racer
    from akshare.stock.cons import zh_js_decode

    path = folder / f"{symbol}.txt"
    data = download(path, f"https://finance.sina.com.cn/staticdata/us/{symbol}", offline)
    encoded = data.decode("ascii").split("=", 1)[1].split(";", 1)[0].strip().strip('"')
    decoder = py_mini_racer.MiniRacer()
    decoder.eval(zh_js_decode)
    rows = decoder.call("d", encoded)
    bars = pd.DataFrame(rows)
    bars.index = pd.to_datetime(bars.pop("date")).dt.normalize()
    bars = bars[["open", "high", "low", "close", "volume"]].astype(float).sort_index()
    bars = bars.loc["2013-01-01":]
    if bars.empty or not bars.index.is_unique or (bars.close <= 0).any():
        raise ValueError("Missing or invalid archived quotes")
    return bars


def cache_quotes(folder, offline):
    from concurrent.futures import ThreadPoolExecutor

    directory = folder / "us_prior_quotes"
    directory.mkdir(exist_ok=True)

    def job(s):
        try:
            data = fetch_bars(directory, s, offline)
            data.to_parquet(directory / f"{s}.parquet")
            return dict(
                symbol=s,
                first=str(data.index.min().date()),
                last=str(data.index.max().date()),
                rows=len(data),
                sha256=hashlib.sha256((directory / f"{s}.txt").read_bytes()).hexdigest(),
            )
        except (OSError, ValueError, IndexError, KeyError, TypeError, requests.RequestException) as e:
            return dict(symbol=s, error=str(e)[:120])

    with ThreadPoolExecutor(3) as pool:
        return {r["symbol"]: r for r in pool.map(job, [*ISSUERS, "FB", "UTX"])}


def match_filing(doc, removed):
    recent = doc["filings"]["recent"]
    hits = []
    for day, form, accession in zip(recent["filingDate"], recent["form"], recent["accessionNumber"]):
        delta = abs((date.fromisoformat(day) - removed).days)
        if form == "25-NSE" and delta <= 60:
            hits.append((delta, day, accession))
    if not hits:
        return {}
    _, day, accession = min(hits)
    cik = int(doc["cik"])
    return dict(
        issuer=doc["name"],
        cik=cik,
        filing=day,
        accession=accession,
        sec_url=f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-','')}/{accession}-index.html",
    )


def audit_events(folder, records, quotes, offline):
    sec = folder / "us_sec"
    sec.mkdir(exist_ok=True)
    events = []
    for (_, prev), (day, now) in zip(records, records[1:]):
        if day < START:
            continue
        for s in sorted(prev - now):
            row = dict(symbol=s, observed=day.isoformat(), status="index_removal_only")
            if s in ISSUERS:
                path = sec / f"CIK{ISSUERS[s]:010d}.json"
                try:
                    data = download(path, "https://data.sec.gov/submissions/" + path.name, offline)
                    report = json.loads(data)
                    if int(report["cik"]) != ISSUERS[s]:
                        raise ValueError("CIK mismatch")
                    info = match_filing(report, day)
                    if info:
                        row.update(
                            info,
                            status="issuer_25_NSE_near_removal",
                            sha256=hashlib.sha256(data).hexdigest(),
                        )
                        quote = quotes.get(s, {})
                        if quote.get("last"):
                            last = date.fromisoformat(quote["last"])
                            row["quote_end"] = last.isoformat()
                            row["quote_check"] = "near" if 0 <= (day - last).days <= 60 else "quarantine"
                            row["quote_rows"] = quote["rows"]
                except (OSError, ValueError, requests.RequestException) as exc:
                    row.update(status="unverified", error=str(exc)[:140])
            if (s == "FB" and "META" in now) or (s == "UTX" and "RTX" in now):
                row["status"] = "symbol_transition"
            events.append(row)
    save_csv(
        folder / "us_removals.csv",
        [
            "symbol",
            "observed",
            "status",
            "issuer",
            "cik",
            "filing",
            "accession",
            "sec_url",
            "sha256",
            "quote_end",
            "quote_check",
            "quote_rows",
            "error",
        ],
        events,
    )
    return events


def coverage(root, symbols, snapshots):
    import pandas as pd

    def available(s):
        frame = pd.read_parquet(root / f"us_{s}.parquet", columns=["open", "volume"])
        if s == "SQ":
            frame = pd.concat(
                [
                    frame.loc[:"2025-01-17"],
                    pd.read_parquet(root / "block_XYZ.parquet", columns=["open", "volume"]),
                ],
                verify_integrity=True,
            )
        return (frame.open > 0) & (frame.volume > 0)

    quotes = pd.concat({s: available(s) for s in symbols}, axis=1).sort_index()
    first = quotes.loc[~quotes.index.to_period("M").duplicated()]
    first.index = first.index.strftime("%Y-%m")
    rows = []
    for month, flags, observed, members in snapshots:
        key = month.strftime("%Y-%m")
        if members is None:
            rows.append(dict(month=key))
            continue
        mapping = aliases(members, month - timedelta(days=1))
        mapped = {s for s in symbols if flags[s]}
        priced = {
            s for s in mapped if key in first.index and pd.notna(first.at[key, s]) and first.at[key, s]
        }
        missing = members - {mapping[s] for s in mapped}
        rows.append(
            dict(
                month=key,
                snapshot=observed.isoformat(),
                components=len(members),
                mapped=len(mapped),
                priced=len(priced),
                missing_count=len(missing),
                missing_symbols=" ".join(sorted(missing)),
                missing_open=" ".join(sorted(mapped - priced)),
            )
        )
    save_csv(
        root / "validation/us_coverage.csv",
        [
            "month",
            "snapshot",
            "components",
            "mapped",
            "priced",
            "missing_count",
            "missing_symbols",
            "missing_open",
        ],
        rows,
    )
    return rows


def run(root, offline):
    records, symbols, snapshots = membership(root, offline)
    folder = root / "validation"
    quotes = cache_quotes(folder, offline)
    events = audit_events(folder, records, quotes, offline)
    rows = coverage(root, symbols, snapshots)
    usable = [r for r in rows if "components" in r]
    total = sum(r["components"] for r in usable)
    report = dict(
        source=SOURCE,
        source_hashes=FILES,
        snapshots=EXTRA_SNAPSHOTS,
        start=usable[0]["month"],
        end=usable[-1]["month"],
        months=len(usable),
        symbols=len(symbols),
        component_months=total,
        mapped_months=sum(r["mapped"] for r in usable),
        priced_months=sum(r["priced"] for r in usable),
        latest={k: v for k, v in usable[-1].items() if k != "missing_symbols"},
        removals=len(events),
        sec_candidates=len(ISSUERS),
        sec_matched=sum("filing" in e for e in events),
        quotes_near=sum(e.get("quote_check") == "near" for e in events),
        quotes_quarantined=sum(e.get("quote_check") == "quarantine" for e in events),
        notes=[
            "上月末成分。来源冻结，覆盖期外保持未知。",
            "月首有正开盘价和成交量仅表示存在行情。",
            "指数移除不等于退市。25-NSE 为发行人级申报线索，不代表退市日期、股票类别或最终回收价值。",
            "历史报价只用于核查，未计入覆盖率或收益，仍有显著选样与幸存者偏差。",
        ],
    )
    (folder / "us_members_audit.json").write_text(
        json.dumps(dict(report, quotes=quotes), ensure_ascii=False, indent=2)
    )
    print(
        json.dumps({k: v for k, v in report.items() if k not in ["source_hashes", "snapshots", "notes"]})
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true")
    run(ROOT, parser.parse_args().offline)
