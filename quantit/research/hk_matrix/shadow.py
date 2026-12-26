"""HK-Matrix-F1 event journal and read-only workbench projection (no broker imports)."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

HK = ZoneInfo("Asia/Hong_Kong")
DIR = Path("research/hk_matrix")
JOURNAL = DIR / "forward/observations.sqlite3"
REPORT = DIR / "20261226.html"
PLAN = Path(__file__).resolve().parents[3] / "research/hk-matrix/FORWARD.md"
DIGEST = "71572ad6f564580bae4c1b84dd72f29f71113056baaebe9c73a79017d1e292aa"
LOCK_SHA = "2227092a17a6b1c8d4fa4e2c9861fc4e052a1a2ee48c7712a5938bf4da0e79d1"
VERSION = "HK-Matrix-F1"
TRACKS = {"ic": "IC 多因子选股", "rule": "基本面与低风险组合", "put": "弱势股认沽"}

SCHEMA = """
CREATE TABLE registration(
    id INTEGER PRIMARY KEY CHECK(id=1), version TEXT, registered_at TEXT, first_session TEXT,
    plan TEXT, study_lock TEXT);
CREATE TABLE rankings(day TEXT PRIMARY KEY, captured TEXT, payload TEXT);
CREATE TABLE samples(
    id INTEGER PRIMARY KEY, track TEXT NOT NULL CHECK(track IN ('ic','rule','put')),
    day TEXT NOT NULL REFERENCES rankings(day), item TEXT NOT NULL, captured TEXT NOT NULL,
    entry TEXT NOT NULL, due TEXT NOT NULL, contract TEXT, detail TEXT NOT NULL,
    UNIQUE(track,day,item), CHECK(day<entry AND entry<due));
CREATE TABLE outcomes(
    sample INTEGER PRIMARY KEY REFERENCES samples(id), recorded TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('settled','no_entry','zero_recovery')),
    exit TEXT, net REAL, benchmark REAL, evidence TEXT NOT NULL);
CREATE TABLE gaps(track TEXT, day TEXT, noticed TEXT, PRIMARY KEY(track,day));
CREATE TABLE heartbeat(id INTEGER PRIMARY KEY CHECK(id=1), checked TEXT, next_session TEXT, errors TEXT);
"""


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def first_session(now):
    import exchange_calendars as xc

    if now.utcoffset() is None:
        raise ValueError("登记时间缺少时区")
    cal = xc.get_calendar("XHKG")
    d = cal.date_to_session(now.astimezone(HK).date().isoformat(), direction="next")
    return (d if now < cal.session_close(d) else cal.next_session(d)).date().isoformat()


def initialize(db, now, first, lock):
    if hashlib.sha256(PLAN.read_bytes()).hexdigest() != DIGEST:
        raise ValueError("前瞻协议摘要不符")
    if lock != LOCK_SHA or first != first_session(now):
        raise ValueError("研究锁定表或首个跟踪日不符")
    # SQLite REPLACE issues implicit deletes only visible to recursive triggers.
    db.execute("PRAGMA recursive_triggers=ON")
    db.executescript("BEGIN;\n"+SCHEMA)
    with db:
        for table in ("registration", "rankings", "samples", "outcomes", "gaps"):
            for op in ("UPDATE", "DELETE"):
                db.execute(f"CREATE TRIGGER protect_{table}_{op} BEFORE {op} ON {table} "
                           "BEGIN SELECT RAISE(ABORT, 'immutable history'); END")
        db.execute("INSERT INTO registration VALUES(1,?,?,?,?,?)", (VERSION, now.isoformat(), first, DIGEST, lock))


def registration(db):
    row = db.execute("SELECT version,registered_at,first_session,plan,study_lock "
                     "FROM registration WHERE id=1").fetchone()
    if (not row or row[0] != VERSION or row[3] != DIGEST or row[4] != LOCK_SHA
            or row[2] != first_session(datetime.fromisoformat(row[1]))):
        raise ValueError("前瞻登记与协议不符")
    return row[1], row[2]


def summary(db, now):
    registered, first = registration(db)
    beat = db.execute("SELECT checked,next_session,errors FROM heartbeat").fetchone()
    checked, next_day, errors = beat if beat else (None, first, "{}")
    problems = json.loads(errors)
    if not checked or now - datetime.fromisoformat(checked) > timedelta(hours=1):
        problems["service"] = "前瞻采集已超过一小时未更新，请检查定时任务。"
    tracks = []
    for key, name in TRACKS.items():
        args = (key,)
        last, count, pending, settled, skipped, net, benchmark, paired, zero = db.execute("""
            SELECT max(day), count(DISTINCT day),
              count(CASE WHEN status IS NULL AND (track!='put' OR contract IS NOT NULL) THEN 1 END),
              count(o.net), count(CASE WHEN status='no_entry' OR (track='put' AND contract IS NULL) THEN 1 END),
              avg(o.net), avg(o.benchmark), count(o.benchmark),
              count(CASE WHEN status='zero_recovery' THEN 1 END)
            FROM samples s LEFT JOIN outcomes o ON s.id=o.sample WHERE track=?""", args).fetchone()
        gaps = db.execute("SELECT count(*) FROM gaps WHERE track=?", args).fetchone()[0]
        recent = []
        for day, entry, due, contract, detail, status, exit_day, ret, ref in db.execute("""
            SELECT day,entry,due,contract,detail,status,exit,o.net,o.benchmark
            FROM samples s LEFT JOIN outcomes o ON s.id=o.sample
            WHERE track=? ORDER BY day DESC,s.id LIMIT 15""", args):
            recent.append(dict(day=day, entry=entry, due=due, contract=contract, exit=exit_day,
                               symbols=json.loads(detail)["symbols"], net=ret, benchmark=ref,
                               status=status or ("no_contract" if key=="put" and not contract else "pending")))
        warnings = [problems.get(key)]
        if gaps:
            warnings.append(f"有 {gaps} 个应登记交易日漏采，未追开。")
        tracks.append(dict(id=key, name=name, horizon=5 if key=="put" else 20, lastSignal=last,
                           signalDays=count, pending=pending, settled=settled, skipped=skipped,
                           meanNet=net, benchmark=benchmark if paired == settled else None,
                           benchmarkCount=paired, zeroRecovery=zero, recent=recent, missedDays=gaps,
                           error=" ".join(filter(None, warnings)) or None))
    return dict(registeredAt=registered, firstSession=first, checkedAt=checked, nextSession=next_day,
                tracks=tracks, error=problems.get("service"))


def read(root):
    path = root / JOURNAL
    available = (root / REPORT).is_file()
    if not path.exists():
        return dict(registeredAt=None, firstSession=None, checkedAt=None, nextSession=None,
                    tracks=[], error=None, reportAvailable=available)
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=3)) as db:
        db.execute("BEGIN")
        return dict(**summary(db, datetime.now(HK)), reportAvailable=available)
