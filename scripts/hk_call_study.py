"""Publish the registered call exit comparisons separately from HK-Matrix-1."""
import argparse
from contextlib import closing
import hashlib
from io import BytesIO
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

import pandas as pd

from quantit.research.hk_matrix import flex_calls

NAME = "20261226-call-flex10.sqlite3"
WHEEL = flex_calls.PLAN.parent
FILES = {
    "aa": "387fd5019f73ef464250d6334a20fb9ebf9b21dbdcc5a8b811b21c5e8750f063",
    "hkex": "d41fe0d4edeebe8dcbcf3fc9bf27ea6d4249ce36c779095b87c2f49aceb6f846",
}
METADATA = ("Call-Flex10", "2026-12-17", "2026-12-11", flex_calls.PLAN_SHA, flex_calls.LOCK_SHA)


def evidence():
    if hashlib.sha256(flex_calls.PLAN.read_bytes()).hexdigest() != flex_calls.PLAN_SHA:
        raise ValueError("call protocol differs")
    tables = {}
    for name, expected in FILES.items():
        raw = (WHEEL / f"call_flex10_{name}.csv").read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError(f"changed call study evidence: {name}")
        tables[name] = pd.read_csv(BytesIO(raw), float_precision="round_trip")
    return tables


def verify(db):
    if list(map(tuple, db.execute("SELECT * FROM call_release"))) != [METADATA]:
        raise ValueError("call release differs")
    data = {}
    for name, frame in evidence().items():
        stored = pd.read_sql(f"SELECT * FROM {name} ORDER BY rowid", db)
        pd.testing.assert_frame_equal(stored, frame, check_exact=True)
        data[name] = stored.to_dict("records")
    return data


def publish(target):
    """Only complete files can become visible. Never replace an existing study."""
    tables = evidence()
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as scratch:
        path = Path(scratch) / NAME
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE call_release(version,aa_cutoff,hkex_cutoff,plan,lock_sha)")
            db.execute("INSERT INTO call_release VALUES(?,?,?,?,?)", METADATA)
            for name, frame in tables.items():
                frame.to_sql(name, db, index=False)
            db.execute("CREATE UNIQUE INDEX aa_key ON aa(period,cost,policy)")
            db.execute("CREATE UNIQUE INDEX hkex_key ON hkex(model,cost_bps,policy)")
            db.commit()
            verify(db)
        os.link(path, target)


def replay():
    root = Path.home() / ".quantit"
    tables = evidence()
    raw = subprocess.check_output([sys.executable, str(WHEEL / "flex_replay.py")])
    pd.testing.assert_frame_equal(pd.read_csv(BytesIO(raw)), tables["aa"], rtol=1e-9, atol=1e-9)
    pd.testing.assert_frame_equal(flex_calls.run(root), tables["hkex"], rtol=1e-9, atol=1e-9)


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--replay", action="store_true", help="recompute both tables from local archives")
    args.add_argument("--publish", action="store_true", help="write the signed-off CSV results to a new DB")
    opts = args.parse_args()
    path = Path.home() / ".quantit/research/hk_matrix" / NAME
    if opts.replay:
        replay()
    if opts.publish:
        publish(path)
    if opts.publish or not opts.replay:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            verify(db)
    print("Verified Call-Flex10")


if __name__ == "__main__":
    main()
