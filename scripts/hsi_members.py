"""Rebuild the historical HSI intersection using official reviews, Appendix 1."""
from __future__ import annotations

import argparse
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re

import pandas as pd

ROOT = Path.home()/".quantit/research/factor_lab"
URL = "https://www.hsi.com.hk/content/dam/wpb/hsil/en_hk/press_releases/content/{}.pdf"
NOTICE = "https://origin-www.hsi.com.hk/static/uploads/contents/en/news/indexChgNotice/20251230T170000.pdf"
RELEASES = """
20210226T000000 20210521T000000 20210820T000000 20211119T000000
20220218T000000 20220520T000000 20220819T000000 20221118T000000
20230224T163000 20230512T175000 20230818T183005 20231117T180000
20240216T000000 20240517T180000 20240816T180003 20241122T174500
20250221T174505 20250516T174501 20250822T174500 20251121T174500
20260213T174500 20260522T174500 20260821T174500 20261120T174500
""".split()


def parse_pdf(raw):
    import fitz

    before, after = set(), set()
    with fitz.open(stream=raw, filetype="pdf") as doc:
        pages = [p for p in doc if "Appendix 1" in p.get_text()[:80]
                 and "Hang Seng Index" in p.get_text()[:80]]
        text = " ".join(" ".join(p.get_text().split()) for p in pages)
        effective = re.search(r"Effective (\d+ \w+ \d{4})", text)
        count = (re.search(r"Number of Constituents(?: \(.*?\))?\s*:? (\d+)", text)
                 or re.search(r"Total (\d+) 100\.00", text))
        if not count or not effective:
            raise ValueError("HSI appendix metadata missing")
        for page in pages:
            # Several vintages use different page scales. Match code and the
            # two trailing columns of weights in the same physical table row.
            words = page.get_text("words")
            for x, y, _, _, code, *_ in words:
                if x > page.rect.width*.37 or not code.isdigit():
                    continue
                row = sorted((a,v) for a,b,_,_,v,*_ in words if abs(b-y)<1.7 and a>x+1)
                if len(row)<4 or not all(re.fullmatch(r"(\d+\.\d+|[-–])", v) for a,v in row[-2:]):
                    continue
                symbol = f"{int(code):04d}.HK"
                for names, (_, value) in zip((before,after), row[-2:]):
                    if "." in value:
                        names.add(symbol)
        if len(after) != int(count[1]) or not before:
            raise ValueError("HSI published constituent count mismatch")
        return datetime.strptime(effective[1], "%d %B %Y").date().isoformat(), before, after


def timeline(directory):
    import requests

    directory.mkdir(parents=True, exist_ok=True)
    states, sources = {}, []
    previous = None
    for stamp in RELEASES:
        path = directory/f"h{stamp[:8]}.pdf"
        url = URL.format(stamp)
        if not path.exists():
            response = requests.get(url, timeout=45)
            response.raise_for_status()
            raw = response.content
        else:
            raw = path.read_bytes()
        date, before, after = parse_pdf(raw)
        if not path.exists():
            path.write_bytes(raw)
        if not stamp[:8] < date.replace("-","") or (states and date <= max(states)):
            raise ValueError(f"Invalid publication or effective date {date}")
        if date == "2026-03-09":
            previous = previous - {"0011.HK"}
            states["2026-01-15"] = previous
            sources.append(dict(effective="2026-01-15",url=NOTICE,deleted=["0011.HK"]))
        if previous is not None and previous != before:
            raise ValueError(f"Unexplained interim changes {date}: {previous ^ before}")
        states[date] = after
        previous = after
        sources.append(dict(effective=date, url=url, sha256=sha256(raw).hexdigest(),
                            count=len(after),added=sorted(after-before),deleted=sorted(before-after)))
    return states, sources


def membership(states, symbols, months):
    """Use the previous calendar month end. Never extrapolate past a quarterly cycle."""
    rows = []
    for month in months:
        cutoff = (month-1).end_time.date().isoformat()
        date = max((d for d in states if d<=cutoff), default=None)
        if not date or month > pd.Period(date, freq="M")+3:
            rows.append([None]*len(symbols))
        else:
            rows.append([int(s in states[date]) for s in symbols])
    return pd.DataFrame(rows, index=months, columns=symbols, dtype="Int8").rename_axis("month")


def build(root=ROOT):
    directory = root/"validation"
    states, sources = timeline(directory/"hsi")
    manifest = json.loads((root/"manifest.json").read_text())
    symbols = [r["symbol"] for r in manifest if r["venue"]=="hk" and "error" not in r]
    months = pd.period_range("2021-04","2026-12",freq="M")
    frame = membership(states, symbols, months)
    if frame.isna().any().any():
        raise ValueError("Incomplete quarterly membership")
    data = {s:pd.read_parquet(root/f"hk_{s}.parquet") for s in symbols}
    valid = pd.concat({s:f.open.gt(0) & f.volume.gt(0) for s,f in data.items()},axis=1).sort_index()
    periods = valid.index.to_period("M")
    first = valid.loc[~periods.duplicated()].copy()
    first.index = first.index.to_period("M")
    gaps, exit_gaps = {}, {}
    coverage = []
    for month, row in frame.iterrows():
        selected = set(row.index[row.eq(1)])
        full = states[max(d for d in states if d < str(month.start_time.date()))]
        unavailable = sorted(s for s in selected if month not in first.index or pd.isna(first.at[month,s])
                             or not first.at[month,s])
        if unavailable:
            gaps[str(month)] = unavailable
        if month+1 in first.index:
            missing_exit = sorted(s for s in selected if pd.isna(first.at[month+1,s])
                                  or not first.at[month+1,s])
            if missing_exit:
                exit_gaps[str(month)] = missing_exit
        elif month != months[-1]:
            raise ValueError(f"Missing entire month after {month}")
        coverage.append(dict(month=str(month), full=len(full), local=len(selected),
                             absent=sorted(full-selected), missingOpening=unavailable))
    report = dict(sources=sources, coverage=coverage, missingOpenings=gaps,
                  missingNextOpenings=exit_gaps, lastObservedOpening=str(first.index[-1]),
                  localLastQuotes={s:str(f.index.max().date()) for s,f in data.items()},
                  omittedFiles=[r for r in manifest if r["venue"]=="hk" and "error" in r])
    (directory/"hk_members_audit.json").write_text(json.dumps(report,indent=2))
    frame.to_csv(directory/"hk_members.csv")
    print(frame.shape, frame.sum(axis=1).agg(["min","max"]).to_dict(),gaps)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root",type=Path,default=ROOT)
    build(parser.parse_args().root)
