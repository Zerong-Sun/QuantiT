"""Refresh the standalone annual-report archive. Never writes broker data."""

from __future__ import annotations

import argparse
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

import requests

ROOT = Path.home() / ".quantit/research/factor_lab"
URL = "https://datacenter.eastmoney.com/securities/api/data/v1/get"


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, allow_nan=False)
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        tmp.write(text)
    os.replace(tmp.name, path)


def download(root, item, refresh):
    venue, symbol = item["venue"], item["symbol"]
    if not re.fullmatch(r"[A-Z0-9.-]{1,20}", symbol):
        raise ValueError("Invalid symbol in manifest")
    path = root / "fundamentals" / f"{venue}_{symbol}.json"
    if path.exists() and not refresh:
        return
    code = symbol.split(".")[0].zfill(5) if venue == "hk" else ("XYZ" if symbol == "SQ" else symbol)
    tags = (
        ["HKF10_FN_MAININDICATOR"]
        if venue == "hk"
        else ["USF10_FN_GMAININDICATOR", "USF10_FN_BMAININDICATOR", "USF10_FN_IMAININDICATOR"]
    )
    for tag in tags:
        response = requests.get(
            URL,
            params=dict(
                reportName="RPT_" + tag,
                columns="ALL",
                pageNumber=1,
                pageSize=25,
                sortTypes="-1",
                sortColumns="REPORT_DATE",
                client="PC",
                source="F10" if venue == "hk" else "SECURITIES",
                filter=f'(SECURITY_CODE="{code}")(DATE_TYPE_CODE="001")',
            ),
            timeout=12,
        )
        response.raise_for_status()
        rows = (response.json().get("result") or {}).get("data", [])
        if not rows:
            continue
        if (
            any(r.get("SECURITY_CODE") != code or r.get("DATE_TYPE_CODE") != "001" for r in rows)
            or len({r.get("ORG_CODE") for r in rows}) != 1
        ):
            raise ValueError("Ambiguous entity or period")
        write_json(
            path,
            dict(
                venue=venue,
                symbol=symbol,
                report=tag,
                source=response.url,
                fetched=datetime.now(timezone.utc).isoformat(),
                rows=rows,
            ),
        )
        return
    raise ValueError("No annual reports")


def sync(root, refresh=False):
    tasks = [x for x in json.loads((root / "manifest.json").read_text()) if x["venue"] in ("us", "hk")]

    def job(row):
        try:
            download(root, row, refresh)
        except (ValueError, OSError, requests.RequestException) as exc:
            return {"symbol": row["symbol"], "reason": str(exc)[:160]}

    with ThreadPoolExecutor(3) as workers:
        errors = list(filter(None, workers.map(job, tasks)))
    write_json(root / "fundamentals/download_errors.json", errors)
    print("requested", len(tasks), "failures", len(errors), errors[:5], flush=True)


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--refresh", action="store_true", help="Refresh cached overseas financial reports"
    )
    group.add_argument("--offline", action="store_true", help="Use local files only")
    args = parser.parse_args()
    if not args.offline:
        sync(ROOT, args.refresh)
    from quantit.research.fundamental_lab import build

    result = build(ROOT)
    status = ROOT / "fundamentals/download_errors.json"
    if status.exists():
        count = len(json.loads(status.read_text()))
        if count:
            result["notes"].append(f"最近一次抓取有 {count} 项失败，已有缓存继续使用，其余缺失。")
    if not result["factors"]:
        raise SystemExit("No usable statements, retaining previous results")
    write_json(ROOT / "results/fundamental.json", result)
    print(result["coverage"])


if __name__ == "__main__":
    main()
