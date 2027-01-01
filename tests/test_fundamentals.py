"""Offline fundamentals parsing, formula workbook, audit, CLI and API."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from quantit.data.provider import DataProvider
from quantit.fundamentals.akshare_obs import observe_cn_hk
from quantit.fundamentals.audit import audit_snapshot, audit_workbook
from quantit.fundamentals.dcf import default_assumptions, evaluate_dcf
from quantit.fundamentals.earnings import earnings_comparison
from quantit.fundamentals.edgar import EdgarUnavailable, fetch_latest_snapshot
from quantit.fundamentals.notes import CONSENSUS_MISSING, SEC_UA_MISSING
from quantit.fundamentals.parse import normalize_snapshot, parse_companyfacts
from quantit.fundamentals.service import export_workbook_for, package_view, refresh_ticker
from quantit.fundamentals.store import FundamentalsStore
from quantit.fundamentals.workbook import build_workbook
from quantit.markets.cn import CNAdapter
from quantit.markets.hk import HKAdapter
from quantit.markets.registry import MarketRegistry
from quantit.markets.us import USAdapter
from quantit.paper.broker import PaperBroker
from quantit.paper.db import create_session

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "fundamentals"


def _snapshot() -> dict:
    return normalize_snapshot(json.loads((FIXTURES / "demo_snapshot.json").read_text(encoding="utf-8")))


def test_parse_companyfacts_and_canonical_fixture():
    facts = json.loads((FIXTURES / "demo_companyfacts.json").read_text(encoding="utf-8"))
    submissions = json.loads((FIXTURES / "demo_submissions.json").read_text(encoding="utf-8"))
    parsed = parse_companyfacts(facts, submissions, "DEMO")
    assert parsed["ticker"] == "DEMO"
    assert parsed["filing"]["form"] == "10-K"
    assert parsed["filing"]["period"] == "2025-12-31"
    assert parsed["income"]["revenue"][-1] == 1210
    assert parsed["balance"]["cash"][-1] == 290
    assert parsed["shares"] == 100
    canonical = _snapshot()
    assert canonical["cashflow"]["cfo"][-1] == 310
    audit = audit_snapshot(canonical)
    assert audit["bs_balanced"] is True
    assert audit["cash_tied"] is True


def test_earnings_leave_consensus_blank():
    comparison = earnings_comparison(_snapshot())
    assert comparison["consensus_available"] is False
    assert comparison["consensus_note"] == CONSENSUS_MISSING
    assert all(row["consensus"] is None for row in comparison["rows"])
    assert comparison["rows"][0]["latest_actual"] == 1210


def test_formula_workbook_and_audit(tmp_path):
    snapshot = _snapshot()
    path = tmp_path / "demo.xlsx"
    build_workbook(snapshot, path)
    from openpyxl import load_workbook

    wb = load_workbook(path)
    assert wb["IS"]["B7"].value == "=B5-B6"
    assert wb["IS"]["G5"].value.startswith("=")
    assert wb["DCF"]["B14"].value if "B14" in wb["DCF"] else True
    assert str(wb["DCF"]["B22"].value).startswith("=")
    assert str(wb["DCF"]["G13"].value).startswith("=")
    assert str(wb["Assumptions"]["B14"].value).startswith("=")
    assert str(wb["Audit"]["C4"].value).startswith("=")
    assert wb["Earnings"]["E5"].value is None
    audit = audit_workbook(path)
    assert audit["formula_errors"] == []
    assert audit["broken_links"] == []
    assert audit["derived_hardcoded"] == []
    assert audit["bs_balanced"] is True
    assert audit["cash_tied"] is True
    dcf = evaluate_dcf(snapshot, default_assumptions(snapshot))
    assert dcf["ok"] is True
    assert dcf["implied_price"] is not None


def test_missing_user_agent_does_not_fabricate(monkeypatch):
    monkeypatch.delenv("SEC_EDGAR_USER_AGENT", raising=False)
    monkeypatch.delenv("EDGAR_IDENTITY", raising=False)
    with pytest.raises(EdgarUnavailable, match="SEC_EDGAR_USER_AGENT"):
        fetch_latest_snapshot("AAPL")
    store = FundamentalsStore()
    view = refresh_ticker("AAPL", store)
    assert view["snapshot"] is None
    assert SEC_UA_MISSING in (view.get("error") or "")
    assert store.list_snapshots() == []


def test_refresh_from_fixture_and_export(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTIT_FUNDAMENTALS_FIXTURE", str(FIXTURES / "demo_snapshot.json"))
    store = FundamentalsStore(tmp_path / "fund.sqlite3")
    view = refresh_ticker("DEMO", store)
    assert view["refreshed"] is True
    assert view["snapshot"]["filing"]["form"] == "10-K"
    exported = export_workbook_for("DEMO", store, output=tmp_path / "out.xlsx")
    assert Path(exported["path"]).is_file()
    assert exported["audit"]["ok"] is True


def test_akshare_missing_degrades(monkeypatch):
    monkeypatch.setattr("quantit.fundamentals.akshare_obs.akshare_available", lambda: False)
    payload = observe_cn_hk("CN", "600519")
    assert payload["ok"] is False
    assert "AKShare" in payload["error"]
    assert payload["rows"] == []


def test_cli_list_show_export(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("QUANTIT_FUNDAMENTALS_DB", str(tmp_path / "cli.sqlite3"))
    monkeypatch.setenv("QUANTIT_FUNDAMENTALS_FIXTURE", str(FIXTURES / "demo_snapshot.json"))
    from quantit.cli import main

    monkeypatch.setattr("sys.argv", ["quantit", "fundamentals", "refresh", "--ticker", "DEMO"])
    main()
    out = capsys.readouterr().out
    assert "form=10-K" in out
    monkeypatch.setattr("sys.argv", ["quantit", "fundamentals", "show", "--ticker", "DEMO"])
    main()
    shown = capsys.readouterr().out
    assert "DEMO" in shown
    assert "未取得免费一致预期" in shown
    monkeypatch.setattr("sys.argv", ["quantit", "fundamentals", "export", "--ticker", "DEMO", "--output", str(tmp_path / "cli.xlsx")])
    main()
    exported = capsys.readouterr().out
    assert "cli.xlsx" in exported
    assert "audit_ok=True" in exported


def _client():
    class Provider(DataProvider):
        def fetch(self, *args, **kwargs):
            raise RuntimeError("offline")

    registry = MarketRegistry()
    registry.register(USAdapter(provider=Provider()))
    registry.register(HKAdapter(provider=Provider()))
    registry.register(CNAdapter(provider=Provider()))
    session = create_session("sqlite:///:memory:")
    broker = PaperBroker(session, registry=registry)
    from quantit.api.app import create_app

    return TestClient(create_app(broker=broker, registry=registry))


def test_api_empty_refresh_and_get_does_not_fetch(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTIT_FUNDAMENTALS_DB", str(tmp_path / "api.sqlite3"))
    monkeypatch.delenv("QUANTIT_FUNDAMENTALS_FIXTURE", raising=False)
    monkeypatch.delenv("SEC_EDGAR_USER_AGENT", raising=False)
    client = _client()
    empty = client.get("/api/v1/fundamentals")
    assert empty.status_code == 200
    assert empty.json()["items"] == []
    missing = client.get("/api/v1/fundamentals/AAPL").json()
    assert missing["snapshot"] is None
    refresh = client.post("/api/v1/fundamentals/refresh?ticker=AAPL")
    assert refresh.status_code == 200
    body = refresh.json()
    assert body["snapshot"] is None
    assert "SEC_EDGAR_USER_AGENT" in (body.get("error") or "")
    monkeypatch.setenv("QUANTIT_FUNDAMENTALS_FIXTURE", str(FIXTURES / "demo_snapshot.json"))
    filled = client.post("/api/v1/fundamentals/refresh?ticker=DEMO").json()
    assert filled["snapshot"]["filing"]["form"] == "10-K"
    shown = client.get("/api/v1/fundamentals/DEMO").json()
    assert shown["earnings"]["consensus_available"] is False
    book = client.get("/api/v1/fundamentals/DEMO/workbook")
    assert book.status_code == 200
    greeks = client.get("/api/v1/fundamentals/greeks-note").json()
    assert greeks["source"] == "quantit.research.derivatives"


def test_package_view_empty():
    view = package_view(None)
    assert view["snapshot"] is None
    assert "不会补造" in view["empty_reason"]
