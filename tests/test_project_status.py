"""Offline checks for handoff, source verification and read-only reconciliation."""
from datetime import date
import hashlib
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
