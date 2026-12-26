"""Offline checks for handoff, source verification and read-only reconciliation."""
from datetime import date, datetime
import hashlib
import json
import sqlite3

import pandas as pd
import pytest
import requests

from quantit.observatory import sources
from quantit.observatory.catalog import SERIES
from scripts import history_snapshot, project_status


def test_missing_inventory_creates_nothing(tmp_path):
    audit = project_status.audit(tmp_path)
    assert audit["stores"] == {}
    assert set(project_status.STORES) <= audit["errors"].keys()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("bad", ["day", "slot", "final", "error", "daily", "slot_file", None])
def test_hk_auto_reconciles_both_warrant_archives(tmp_path, bad):
    auto, wheel = tmp_path / "hk-auto", tmp_path / "hk-wheel"
    auto.mkdir()
    wheel.mkdir()
    stamp = dict(day="2026-12-24", slot="12:20", final=True)
    data = dict(stamp, orders=[])
    if bad in ("day", "slot", "final", "error"):
        data[bad] = dict(day="2026-12-23", slot="11:35", final=False, error="failed")[bad]
    (auto / "status.json").write_text("{}")
    (auto / "report.json").write_text(json.dumps(dict(stamp, version="V2", wheel=data)))
    day, slot = data["day"], data["slot"].replace(":", "")
    for kind, name in (("slot_file", f"{day}_{slot}.json"), ("daily", f"{day}.json")):
        (wheel / name).write_text(json.dumps(dict(data, orders=["extra"]) if bad == kind else data))
    if bad:
        with pytest.raises(ValueError, match="warrant"):
            project_status.auto(tmp_path, "hk-auto")
    else:
        assert project_status.auto(tmp_path, "hk-auto") == stamp


def test_hk_auto_intraday_only_requires_slot(tmp_path):
    auto, wheel = tmp_path / "hk-auto", tmp_path / "hk-wheel"
    auto.mkdir()
    wheel.mkdir()
    stamp = dict(day="2026-12-24", slot="11:35", final=False)
    (auto / "status.json").write_text("{}")
    (auto / "report.json").write_text(json.dumps(dict(stamp, version="V2", wheel=stamp)))
    (wheel / "2026-12-24_1135.json").write_text(json.dumps(stamp))
    assert project_status.auto(tmp_path, "hk-auto") == stamp


def observations(root, *, day="2026-12-28", ranked="2026-12-28T08:30:00+00:00",
                 captured="2026-12-28T17:00:00+08:00", entry="2026-12-29",
                 due="2027-01-27", gap=None, noticed="2026-12-29T09:00:00+08:00", put=False):
    pytest.importorskip("exchange_calendars")
    from quantit.research.hk_matrix import shadow
    path = root / shadow.JOURNAL
    path.parent.mkdir(parents=True)
    with sqlite3.connect(path) as db:
        shadow.initialize(db, datetime(2026, 12, 26, 15, tzinfo=shadow.HK), "2026-12-28", shadow.LOCK_SHA)
        db.execute("INSERT INTO rankings VALUES(?,?,'{}')", (day, ranked))
        for i in range(5 if put else 1):
            db.execute("INSERT INTO samples(track,day,item,captured,entry,due,contract,detail) "
                       "VALUES(?,?,?,?,?,?,?,?)", ("put" if put else "ic", day, str(i), captured, entry,
                                                  due, str(i) if put else None, '{"symbols":[]}'))
        if gap:
            db.execute("INSERT INTO gaps VALUES(?,?,?)", (gap, day, noticed))
        if put:
            db.execute("INSERT INTO outcomes VALUES(1,?,'settled','2027-01-06',.2,.1,'{}')",
                       ("2027-01-06T17:00:00+08:00",))
            db.execute("INSERT INTO outcomes VALUES(2,?,'zero_recovery',NULL,-1,NULL,'{}')",
                       ("2027-01-11T17:00:00+08:00",))
    return project_status.inspect(root, str(shadow.JOURNAL), "registration", "registered_at")


def test_observation_offsets_and_benchmark_counts(tmp_path):
    tracks = observations(tmp_path, put=True, due="2027-01-06", gap="ic",
                          captured="2026-12-29T09:59:59+09:00")["tracks"]
    ic, _, put = tracks
    assert ic["missedDays"] == 1
    assert (put["settled"], put["benchmarkCount"], put["zeroRecovery"]) == (2, 1, 1)


@pytest.mark.parametrize("invalid", [
    dict(ranked="2026-12-28T08:29:59+00:00"), dict(ranked="2026-12-28T16:30:00"),
    dict(captured="2026-12-28T17:00:00"), dict(captured="2026-12-29T01:00:00+00:00"),
    dict(captured="2026-12-28T16:59:59+09:00"), dict(ranked="2026-12-28T17:00:01+08:00"),
    dict(entry="2026-12-30"), dict(due="2027-01-28"), dict(put=True), dict(gap="ic"),
    dict(gap="put", noticed="2026-12-29T08:59:59+08:00"), dict(gap="unknown"),
    dict(day="2026-12-29", ranked="2026-12-29T17:00:00+08:00", captured="2026-12-29T17:00:00+08:00",
         entry="2026-12-30", due="2027-01-28"),
    dict(day="2026-12-24", ranked="2026-12-24T17:00:00+08:00", captured="2026-12-24T17:00:00+08:00",
         entry="2026-12-28", due="2027-01-26"),
])
def test_observation_rejects_invalid_schedule(tmp_path, invalid):
    with pytest.raises(ValueError, match="HK observation"):
        observations(tmp_path, **invalid)


def test_corrupt_or_incomplete_publication_is_not_accepted(tmp_path):
    root = tmp_path / "strategy-lab/round3"
    root.mkdir(parents=True)
    name = "strategy-lab/round3/review.sqlite3"
    body = b'{"version":"v1"}'
    with sqlite3.connect(tmp_path / name) as db:
        db.execute("CREATE TABLE artifacts(name,content,sha256)")
        for key in ("report", "equity", "futures"):
            db.execute("INSERT INTO artifacts VALUES(?,?,?)", (key, body, hashlib.sha256(body).hexdigest()))
        db.commit()
        assert project_status.inspect(tmp_path, name, "artifacts", None)["version"] == "v1"
        db.execute("UPDATE artifacts SET sha256='changed' WHERE name='equity'")
        db.commit()
        with pytest.raises(ValueError, match="checksum"):
            project_status.inspect(tmp_path, name, "artifacts", None)
        db.execute("DELETE FROM artifacts WHERE name='equity'")
        db.commit()
        with pytest.raises(ValueError, match="incomplete"):
            project_status.inspect(tmp_path, name, "artifacts", None)


def test_history_chart_exchange_dates_and_actions():
    ts = int(pd.Timestamp("2026-12-17 17:00", tz="UTC").timestamp())
    raw = dict(meta=dict(symbol="0001.HK", exchangeTimezoneName="Asia/Hong_Kong", dataGranularity="1d"),
               timestamp=[ts - 86400, ts], indicators=dict(
                   quote=[{k: [None, 4] for k in ("open", "high", "low", "close", "volume")}],
                   adjclose=[{"adjclose": [None, 4]}]),
               events={"splits": {"one": dict(date=ts, numerator=2, denominator=1)},
                       "dividends": {"two": dict(date=ts, amount=.25)}})
    start, end = date(2026, 12, 17), date(2026, 12, 18)
    frame = history_snapshot.chart_frame(raw, "0001.HK", start, end)
    assert list(frame.index.date) == [end]
    assert frame.iloc[0].stock_splits == 2 and frame.iloc[0].dividends == .25
    raw["indicators"]["quote"][0]["close"][-1] = None
    raw["indicators"]["adjclose"][0]["adjclose"][-1] = None
    with pytest.raises(ValueError, match="incomplete"):
        history_snapshot.chart_frame(raw, "0001.HK", start, end)
    raw["meta"].update(regularMarketTime=ts, regularMarketPrice=4)
    checks = []
    result = history_snapshot.chart_frame(raw, "0001.HK", start, end, verify_close=lambda *a: checks.append(a))
    assert result.iloc[-1].close == 4 and checks[0][1] == end
    raw["meta"]["regularMarketTime"] -= 86400
    with pytest.raises(ValueError, match="Stale"):
        history_snapshot.chart_frame(raw, "0001.HK", start, end, verify_close=lambda *a: None)


def test_fred_fallback_full_periods_and_missing_value(monkeypatch):
    page = b'''<html><th scope="row">Series ID</th><td>GS10</td>
    <th scope="row">Frequency</th><td>Monthly</td>
    <th scope="row">Date Range</th><td>2020-01-01 to 2020-03-01</td>
    <table id="data-table-observations"><th scope="row">2020-01-01</th><td>1</td></table>
    <div id="extra-rows">#2020-02-01|    .
    #2020-03-01|   2</div>'''
    def fetch(url):
        if "fredgraph" in url:
            response = requests.Response()
            response.status_code = 403
            response.raise_for_status()
        return page
    monkeypatch.setattr(sources, "get_bytes", fetch)
    payload, extension, origin = sources.download_dataset("FRED", "GS10")
    assert extension == "html" and origin["download_url"].endswith("/data/GS10")
    meta = SERIES["us_treasury10"]
    series = sources.parse_series(meta, payload)
    assert series.tolist()[::2] == [1, 2] and pd.isna(series.iloc[1])
    with pytest.raises(ValueError, match="identity"):
        sources.parse_series(SERIES["us_payroll"], page)
    with pytest.raises(ValueError, match="Incomplete"):
        sources.parse_series(meta, page.replace(b"#2020-02-01|    .", b""))


def test_documented_portfolios_and_navigation_have_sources():
    from pathlib import Path
    import re
    from quantit.api.frontend import PAGES
    from quantit.paper.books import ARCHIVED_HISTORIES, PAPER_BOOKS
    from quantit.research.strategy_lab.paper import WATCH

    root = Path(__file__).resolve().parents[1]
    catalogue = (root / "docs/STRATEGIES.md").read_text()
    ids = {b.book_id for b in PAPER_BOOKS} | ARCHIVED_HISTORIES | WATCH
    assert all(f"`{key}`" in catalogue for key in ids)
    pages = (root / "web/src/App.tsx").read_text().split("const areas = [")[1].split("] as const;")[0]
    paths = set(re.findall(r'\["([\w-]+)", "', pages))
    assert paths == set(PAGES)
    assert all(f"/{path})" in (root / "README.md").read_text() for path in paths)
    for doc in [root / "README.md", root / "AGENTS.md", root / "research/README.md", *(root / "docs").glob("*.md")]:
        for link in re.findall(r'\]\(([^)]+)\)', doc.read_text()):
            if not link.startswith(("http:", "https:", "#")):
                assert (doc.parent / link.split("#")[0]).exists(), (doc, link)


@pytest.mark.parametrize("built", [False, True])
def test_public_pages_load_directly(tmp_path, monkeypatch, built):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from quantit.api import frontend

    (tmp_path / "index.html").write_text("<div>Test UI</div>")
    monkeypatch.setattr(frontend, "frontend_dist", lambda: tmp_path if built else None)
    app = FastAPI()
    frontend.mount_frontend(app)
    with TestClient(app) as client:
        for page in ("", *frontend.PAGES):
            response = client.get("/" + page)
            assert response.status_code == 200
            assert ("Test UI" if built else "npm run build") in response.text
        assert client.get("/api/v1/no-such-endpoint").status_code == 404
