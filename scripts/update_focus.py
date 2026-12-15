"""Append monthly decisions from a new panel, or settle using reviewed adjusted opens."""

import argparse
import json
from pathlib import Path
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
import pandas as pd

from quantit.research.factor_lab import local_panel
from quantit.research.factor_mining import candidates, ranks, select
from quantit.research.focus_ledger import MODELS, previous, record, settle
from scripts.build_focus import ROOT, STORE, decisions
from scripts.run_master_lab import predict

DB = STORE / "focus.sqlite3"


def advance(root, month):
    previous_books = previous(DB, month)
    books = {}
    for venue in ("us", "hk"):
        r, extra, mask, y, _, flags = local_panel(root, venue)
        archived, extras, valid, labels, _, _ = local_panel(ROOT, venue)
        if not archived.columns.equals(r.columns) or month not in flags.index:
            raise ValueError("Refresh panel and check ticker mapping")
        # Freeze training and signal directions to the research archive.
        spec = select(list(candidates(archived, extras, valid)), labels)
        parts = [
            ranks(s.values) * spec[s.key]["direction"]
            for s in candidates(r, extra, mask)
            if spec[s.key]["selected"]
        ]
        models = {"mine_frozen_" + venue: sum(parts) / len(parts)}
        if venue == "hk":
            # Preserve the training panel and append only post-freeze feature history.
            cutoff = pd.Period("2026-11", freq="M")

            def append(old, new):
                return pd.concat([old.loc[:cutoff], new.loc[cutoff + 1 :]])

            returns = append(archived, r)
            models["master_hk"] = predict(
                returns,
                {k: append(v, extra[k]) for k, v in extras.items()},
                append(valid, mask),
                labels.reindex(returns.index),
            )
        for key, score in models.items():
            books[key] = decisions(score, flags, month, previous_books[key]["holdings"])
    record(DB, month, books)


def refresh():
    path = ROOT / "results/focus.json"
    snapshot = json.loads(path.read_text())
    with closing(sqlite3.connect(DB)) as db:
        month, stamp, earliest, books = db.execute(
            "SELECT * FROM cohort ORDER BY month DESC LIMIT 1"
        ).fetchone()
        for item in snapshot["items"]:
            key = item["id"]
            history = [
                dict(month=m, **json.loads(raw))
                for m, raw in db.execute(
                    "SELECT month,raw FROM settlements WHERE model=? ORDER BY month",
                    (key,),
                )
            ]
            item.update(
                forwardMonths=len(history),
                forward=history,
                recordedAt=stamp,
                earliestTrade=earliest,
                asof=str((pd.Period(month) - 1).end_time.date()),
                holdings=[
                    dict(symbol=k, weight=v)
                    for k, v in json.loads(books)[key]["holdings"].items()
                ],
            )
    path.with_suffix(".tmp").write_text(
        json.dumps(snapshot, ensure_ascii=False, allow_nan=False)
    )
    path.with_suffix(".tmp").replace(path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--month", required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--root", type=Path)
    group.add_argument("--opens", type=Path)
    parser.add_argument("--model", choices=list(MODELS))
    args = parser.parse_args()
    month = pd.Period(args.month, freq="M")
    if args.root:
        advance(args.root, month)
    else:
        if not args.model:
            parser.error("--opens requires --model")
        prices = pd.read_csv(args.opens, index_col=0, parse_dates=True)
        print(settle(DB, month, args.model, prices, datetime.now(timezone.utc).date()))
    refresh()
