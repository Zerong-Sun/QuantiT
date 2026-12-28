"""Audit the local workbench data without starting a worker, fetching prices or trading."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3

from quantit.paper.books import ACTIVE_DESK_BOOK_IDS, ARCHIVED_HISTORIES, PAPER_BOOKS

HISTORY = "history/2026-07-01"
LAB = "strategy-lab"
FACTORS = "research/factor_lab"
# One representative table per independent store. Archives, backups, reproduction
# directories and pinned model copies are deliberately outside the active inventory.
STORES = {
    "paper.db": ("accounts", None),
    "research/hk_matrix/forward/observations.sqlite3": ("registration", "registered_at"),
    "research/hk_matrix/20261226-call-flex10.sqlite3": ("call_release", "aa_cutoff"),
    "research/hk_matrix/20261226.sqlite3": ("release", "cutoff"),
    "market/daily.sqlite3": ("daily", "day"),
    "market/hourly.sqlite3": ("hourly", "datetime(t,'unixepoch')"),
    "cache/watchlist_signals/signals.sqlite3": ("signals", "day"),
    f"{FACTORS}/shadow_decisions.sqlite3": ("decisions", "month"),
    f"{FACTORS}/validation/focus.sqlite3": ("cohort", "month"),
    **{f"{HISTORY}/books/{name}.db": ("recovery_days", "day")
       for name in sorted(set(ACTIVE_DESK_BOOK_IDS) | ARCHIVED_HISTORIES)},
    **{f"{LAB}/{name}.sqlite3": columns for name, columns in {
        "equity": ("panel", "date"),
        "futures": ("curve", "date"),
        "macro": ("sources", "through"),
        "vx-early": ("curve", "date"),
        "equity-study": ("equity_ledger", "date"),
        "futures-study": ("futures_ledger", "date"),
        "equity-v2": ("equity_ledger", "date"),
        "strategy-paper": ("events", "session"),
        "round3/equity/equity-v3": ("equity_ledger", "date"),
        "round3/futures/study": ("ledger", "date"),
    }.items()},
}
PUBLICATIONS = {
    "round3": {"report", "equity", "futures"},
    **{folder: {"report", "ledger", "signals"}
       for folder in ("round4", "round4/proxy", "round4/recovery")},
    "round5": {"report", "ledger", "weights", "macroScores", "cases", "politics"},
}
for folder in PUBLICATIONS:
    STORES[f"{LAB}/{folder}/review.sqlite3"] = ("artifacts", None)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_bytes())


def publication(db, expected):
    artifacts = {}
    for name, body, checksum in db.execute("SELECT name,content,sha256 FROM artifacts"):
        require(hashlib.sha256(body).hexdigest() == checksum, f"checksum mismatch: {name}")
        artifacts[name] = body
    require(artifacts.keys() == expected, "incomplete or unknown publication")
    return json.loads(artifacts["report"])["version"]


def check_forward(db, doc):
    from quantit.research.strategy_lab.paper import WATCH, last
    require(not doc["warnings"], "forward publisher reported warnings")
    books = {b["id"]: b for b in doc["books"]}
    models = {m["id"]: m for row, in db.execute("SELECT body FROM studies") for m in json.loads(row)}
    require(books.keys() == models.keys() and len(books) == len(doc["books"]), "study IDs differ")
    logged = {row[0] for row in db.execute("SELECT DISTINCT book FROM events")}
    require(logged == WATCH == {k for k, v in books.items() if v["created"]}, "paper book IDs differ")
    for key, model in models.items():
        require(books[key]["version"] == model["version"], f"{key}: model version differs")
        if key in logged:
            state = last(db, key)
            # Display-only next date and reason text may be enriched by forward.refresh.
            for field in ("version", "created", "cursor", "capital", "cash", "equity", "positions", "pending"):
                require(state[field] == books[key][field], f"{key}: {field} differs")
    return len(logged)


def check_hk_matrix(db):
    version, currency, plan = db.execute("SELECT version,currency,plan FROM release").fetchone()
    protocol = Path(__file__).resolve().parents[1]/"research/hk-matrix/PLAN.md"
    require((version, currency) == ("HK-Matrix-1", "HKD") and
            plan == hashlib.sha256(protocol.read_bytes()).hexdigest(), "HK study protocol differs")
    counts = db.execute("SELECT split,cost,count(DISTINCT model) FROM matrix GROUP BY split,cost").fetchall()
    require(sorted(counts) == [(s, c, 4140) for s in ("review", "train", "validation")
                               for c in (.0025, .005)], "incomplete HK matrix")
    frozen = {row[0] for row in db.execute("SELECT model FROM locked")}
    require(len(frozen) == 4 and frozen == {row[0] for row in db.execute("SELECT model FROM decisions")},
            "HK selections differ")
    for table, count in (("hkex_sources", 12), ("wheel_summary", 72), ("hkex_summary", 72),
                         ("pricing_decision", 3), ("fits", 9)):
        require(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == count, f"incomplete {table}")
    require(not db.execute("SELECT 1 FROM fits WHERE last_exit >= first_oos").fetchone(), "unmatured labels")
    return dict(version=version, candidates=4128, selected=len(frozen),
                passed=db.execute("SELECT sum(eligible) FROM decisions").fetchone()[0])


def check_hk_observations(db, snapshot):
    from quantit.research.hk_matrix.shadow import TRACKS
    from scripts.hk_forward import CAL, cutoff, latest, shift

    def timestamp(raw):
        stamp = datetime.fromisoformat(raw)
        require(stamp.utcoffset() is not None, "HK observation timestamp lacks timezone")
        return stamp

    first = snapshot["firstSession"]
    registered = timestamp(snapshot["registeredAt"])

    def scheduled(track, day):
        return (track in TRACKS and day >= first and
                (track == "put" or (CAL.sessions_distance(first, day) - 1) % 20 == 0))

    rankings = {}
    for day, raw in db.execute("SELECT day,captured FROM rankings"):
        stamp = timestamp(raw)
        require(day >= first and registered <= stamp and latest(stamp) == day and stamp < cutoff(day),
                f"invalid HK observation ranking timestamp: {day}")
        rankings[day] = stamp
    for track, day, raw, entry, due in db.execute("SELECT DISTINCT track,day,captured,entry,due FROM samples"):
        require(scheduled(track, day) and rankings[day] <= timestamp(raw) < cutoff(day),
                f"invalid HK observation timestamp: {track} {day}")
        require(entry == shift(day, 1) and due == shift(entry, 5 if track == "put" else 20),
                f"invalid HK observation entry or due date: {track} {day}")
    require(not db.execute("SELECT 1 FROM samples GROUP BY track,day "
                           "HAVING count(*) != CASE track WHEN 'put' THEN 5 ELSE 1 END").fetchone(),
            "incomplete HK observation cohort")
    for track, day, raw in db.execute("SELECT track,day,noticed FROM gaps"):
        require(scheduled(track, day) and timestamp(raw) >= cutoff(day),
                f"invalid HK observation gap: {track} {day}")
    require(not db.execute("SELECT 1 FROM gaps JOIN samples USING(track,day)").fetchone(),
            "HK observation gap conflicts with registered sample")


def inspect(root, relative, table, date_expr):
    path = root / relative
    require(path.is_file(), "missing file")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=8)) as db:
        db.execute("BEGIN")
        require(db.execute("PRAGMA quick_check").fetchall() == [("ok",)], "SQLite quick_check failed")
        require(db.execute("PRAGMA foreign_key_check").fetchone() is None, "invalid foreign key")
        # Table and expression come exclusively from STORES.
        n, latest = db.execute(f'SELECT count(*), max({date_expr or "NULL"}) FROM "{table}"').fetchone()
        require(n > 0, f"empty table: {table}")
        info = dict(table=table, rows=n, latest=latest)
        if table == "registration":
            from quantit.research.hk_matrix import shadow
            require(n == 1 and hashlib.sha256(shadow.PLAN.read_bytes()).hexdigest() == shadow.DIGEST,
                    "HK observation protocol differs")
            snapshot = shadow.summary(db, datetime.now(shadow.HK))
            check_hk_observations(db, snapshot)
            info.update(first_session=snapshot["firstSession"], checked=snapshot["checkedAt"],
                        service_error=snapshot["error"], tracks=[{k: t[k] for k in
                        ("id", "signalDays", "pending", "settled", "benchmarkCount", "zeroRecovery",
                         "skipped", "missedDays", "error")}
                        for t in snapshot["tracks"]])
        elif table == "call_release":
            from scripts.hk_call_study import verify
            calls = verify(db)
            info.update(hkex_cutoff=db.execute("SELECT hkex_cutoff FROM call_release").fetchone()[0],
                        comparisons={k: len(v) for k, v in calls.items()})
        elif table == "release":
            require(n == 1 and latest == "2026-12-11", "HK matrix cutoff differs")
            info.update(check_hk_matrix(db))
        elif table == "artifacts":
            folder = path.parent.relative_to(root / LAB).as_posix()
            info["version"] = publication(db, PUBLICATIONS[folder])
        elif table == "accounts":
            ids = {row[0] for row in db.execute("SELECT market_id FROM accounts")}
            require(ids == {book.book_id for book in PAPER_BOOKS}, "desk accounts differ from books.py")
            info["runner_marks"] = dict(db.execute("SELECT market_id,max(day) FROM runner_marks GROUP BY market_id"))
        elif table == "events":
            info["forward"] = check_forward(db, read(root / LAB / "strategy-paper.json"))
        elif table == "cohort":
            items = read(root / FACTORS / "results/focus.json")["items"]
            month, stamp, _, books = db.execute("SELECT * FROM cohort ORDER BY month DESC LIMIT 1").fetchone()
            targets = json.loads(books)
            require({i["id"] for i in items} == targets.keys(), "focus models differ")
            for item in items:
                name = item["id"]
                weights = {h["symbol"]: h["weight"] for h in item["holdings"]}
                require(item["recordedAt"] == stamp and weights == targets[name]["holdings"],
                        f"{name}: stale {month} target")
                count = db.execute("SELECT count(*) FROM settlements WHERE model=?", (name,)).fetchone()[0]
                require(item["forwardMonths"] == count, f"{name}: settlement count differs")
        elif table == "daily":
            require(db.execute("SELECT sum(n) FROM coverage").fetchone()[0] == n, "coverage count differs")
    return info


def history(root):
    from scripts.check_history_ledger import check
    if not __debug__:
        raise ValueError("ledger reconciliation requires Python without -O")
    folder = root / HISTORY
    data = read(folder / "report.json")
    entries = data["strategies"]
    active = {e["id"] for e in entries if not e.get("archived") and e["status"] == "ready"}
    retired = {e["id"] for e in entries if e.get("archived")}
    require(active == set(ACTIVE_DESK_BOOK_IDS) and retired == ARCHIVED_HISTORIES, "history roster or state differs")
    require(len(entries) == len(active | retired), "duplicate or blocked histories")
    summary = check(folder)
    return dict(book_days=summary["book_days"], active=len(active), archived=len(retired),
                service=read(folder / "service.json")["state"])


def factors(root):
    from quantit.api.factor_lab import FILES, RETIRED_CANDIDATES
    path = root / FACTORS / "results"
    for name in FILES:
        require(isinstance(read(path / f"{name}.json"), dict), f"{name}: invalid document")
    data = read(path / "catalog.json")
    ids = {s["id"] for s in data["strategies"]}
    require(not ids & RETIRED_CANDIDATES, "rebuild the factor catalog to drop retired candidates")
    return dict(factors=len(data["factors"]), strategies=len(ids))


def auto(root, key):
    data = read(root / key / "report.json")
    require(not read(root / key / "status.json").get("error"), "scheduler reported an error")
    if key == "hk-auto":
        wheel = data["wheel"]
        require(isinstance(wheel, dict) and not wheel.get("error"), "warrant publisher reported an error")
        require(isinstance(data["final"], bool) and wheel.get("final") is data["final"]
                and all(isinstance(data[k], str) and wheel.get(k) == data[k] for k in ("day", "slot")),
                "warrant timestamp differs from V2")
        archive = root / "hk-wheel" / (wheel["day"] + "_" + wheel["slot"].replace(":", "") + ".json")
        require(read(archive) == wheel, "warrant export differs")
        if data["final"]:
            require(read(root / "hk-wheel" / (wheel["day"] + ".json")) == wheel,
                    "warrant closing export differs")
    return dict(day=data["day"], slot=data["slot"], final=data["final"])


def special_situations(root):
    path = root / "special_situations" / "special_situations.sqlite3"
    if not path.is_file():
        return dict(present=False, rows=0, latest=None, daily_pick=None)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=8)) as db:
        db.execute("BEGIN")
        require(db.execute("PRAGMA quick_check").fetchall() == [("ok",)], "special situations quick_check failed")
        rows, latest = db.execute("SELECT count(*), max(scan_date) FROM opportunities").fetchone()
        pick = db.execute(
            "SELECT ticker FROM opportunities WHERE is_daily_pick=1 ORDER BY scan_date DESC LIMIT 1"
        ).fetchone()
        last_scan = db.execute("SELECT value FROM meta WHERE key='last_scan_at'").fetchone()
    return dict(present=True, rows=rows, latest=latest, last_scan=last_scan[0] if last_scan else None,
                daily_pick=pick[0] if pick else None)


def cn_etf_flow(root):
    path = root / "cn_etf_flow" / "cn_etf_flow.sqlite3"
    if not path.is_file():
        return dict(present=False, rows=0, latest=None, behavior=None)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=8)) as db:
        db.execute("BEGIN")
        require(db.execute("PRAGMA quick_check").fetchall() == [("ok",)], "cn etf flow quick_check failed")
        rows, latest = db.execute("SELECT count(*), max(trade_date) FROM days").fetchone()
        behavior = None
        if latest:
            found = db.execute("SELECT behavior FROM days WHERE trade_date=?", (latest,)).fetchone()
            behavior = found[0] if found else None
        last_sync = db.execute("SELECT value FROM meta WHERE key='last_sync_at'").fetchone()
    return dict(present=True, rows=rows, latest=latest, behavior=behavior,
                last_sync=last_sync[0] if last_sync else None)


def news_policy(root):
    path = root / "news" / "news_policy.sqlite3"
    if not path.is_file():
        return dict(present=False, rows=0, latest=None, source_errors=[])
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=8)) as db:
        db.execute("BEGIN")
        require(db.execute("PRAGMA quick_check").fetchall() == [("ok",)], "news policy quick_check failed")
        rows, latest = db.execute(
            "SELECT count(*), max(COALESCE(published_at, fetched_at)) FROM items"
        ).fetchone()
        failures = [row[0] for row in db.execute("SELECT source_id FROM source_status WHERE error IS NOT NULL AND error != ''")]
        last_refresh = db.execute("SELECT value FROM meta WHERE key='last_refresh_at'").fetchone()
    return dict(present=True, rows=rows, latest=latest, last_refresh=last_refresh[0] if last_refresh else None,
                source_errors=failures)


def observatory(root):
    from quantit.observatory.catalog import SERIES, NEWS_SOURCES
    directory = root / "observatory"
    news = read(directory / "news.json")
    require(news["sources"].keys() == NEWS_SOURCES.keys(), "news source list differs")
    failures = [key for key, data in news["sources"].items() if data.get("error")]
    for key in SERIES:
        data = read(directory / "series" / f"{key}.json")
        require(data["id"] == key and data["observations"], f"{key}: invalid series")
        if data.get("error"):
            failures.append(key)
    return dict(series=len(SERIES), news_sources=len(NEWS_SOURCES), last_news=news["updated_at"],
                source_errors=failures)


def audit(root):
    result = {"checked": datetime.now(timezone.utc).isoformat(), "stores": {}, "snapshots": {}, "errors": {}}

    def run(group, name, fn, *args):
        try:
            result[group][name] = fn(root, *args)
        except (AssertionError, OSError, sqlite3.Error, KeyError, ValueError, TypeError, ImportError, IndexError) as exc:
            result["errors"][name] = f"{type(exc).__name__}: {exc}"

    for name, spec in STORES.items():
        run("stores", name, inspect, name, *spec)
    run("snapshots", "history", history)
    run("snapshots", "factors", factors)
    run("snapshots", "observatory", observatory)
    run("snapshots", "news_policy", news_policy)
    run("snapshots", "special_situations", special_situations)
    run("snapshots", "cn_etf_flow", cn_etf_flow)
    for name in ("us-auto", "hk-auto"):
        run("snapshots", name, auto, name)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.home() / ".quantit")
    parser.add_argument("--save", action="store_true", help="Publish a separate local status JSON")
    args = parser.parse_args()
    root = args.root.expanduser().resolve()
    result = audit(root)
    if args.save:
        from quantit.paper.history_data import atomic_json
        atomic_json(root / "audit" / "project-status.json", result)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return int(bool(result["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
