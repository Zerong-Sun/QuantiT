"""Offline special-situations parsing, friction, audit, store, CLI and API."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from quantit.data.provider import DataProvider
from quantit.markets.cn import CNAdapter
from quantit.markets.hk import HKAdapter
from quantit.markets.registry import MarketRegistry
from quantit.markets.us import USAdapter
from quantit.paper.broker import PaperBroker
from quantit.paper.db import create_session
from quantit.special_situations.audit import EMPTY_DAY_NOTE, audit_complete, qualifies_daily_pick, select_daily_pick
from quantit.special_situations.friction import estimate_friction_usd, spread_metrics
from quantit.special_situations.parse import (
    classify_filing,
    parse_filing,
    parse_forced_selling,
    parse_merger,
    parse_odd_lot,
)
from quantit.special_situations.scanner import parse_atom_entries, run_scan, scan_filings
from quantit.special_situations.service import SpecialSituationsWorker, refresh_special_situations
from quantit.special_situations.store import SpecialSituationsStore, default_db_path

NOW = datetime(2026, 12, 27, 8, 0, tzinfo=timezone.utc)
SCAN_DATE = "2026-12-27"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "special_situations"


def _text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _filing(name: str, form: str, ticker: str, company: str, url: str) -> dict:
    return {
        "form": form,
        "ticker": ticker,
        "company": company,
        "filing_date": "2026-12-20",
        "source_url": url,
        "text": _text(name),
    }


ODD = _filing(
    "odd_lot_sc_to_i.txt", "SC TO-I", "ABC", "ABC Corporation",
    "https://www.sec.gov/Archives/edgar/data/1/0000000001/abc-sctoi.txt",
)
ODD_HTML = _filing(
    "odd_lot_sc_to_t.html", "SC TO-T", "DLTA", "DELTA INC",
    "https://www.sec.gov/Archives/edgar/data/2/0000000002/dlta-sctot.htm",
)
PLAIN = _filing(
    "tender_without_odd_lot.txt", "SC TO-I", "PLN", "PLAIN TENDER CORP",
    "https://www.sec.gov/Archives/edgar/data/3/0000000003/pln-sctoi.txt",
)
MERGER = _filing(
    "merger_defm14a.txt", "DEFM14A", "XYZ", "XYZ Inc.",
    "https://www.sec.gov/Archives/edgar/data/4/0000000004/xyz-defm14a.txt",
)
MERGER_8K = _filing(
    "merger_8k_item101.txt", "8-K", "MRG", "Merger Co",
    "https://www.sec.gov/Archives/edgar/data/5/0000000005/mrg-8k.txt",
)
SPIN = _filing(
    "spinoff_10_12b.txt", "10-12B", "PAR", "PARENT HOLDINGS INC.",
    "https://www.sec.gov/Archives/edgar/data/6/0000000006/par-1012b.txt",
)
INDEX = _filing(
    "index_removal_8k.txt", "8-K", "IDX", "Index Co",
    "https://www.sec.gov/Archives/edgar/data/7/0000000007/idx-8k.txt",
)
NOISE = _filing(
    "irrelevant_8k.txt", "8-K", "ERN", "Earnings Co",
    "https://www.sec.gov/Archives/edgar/data/8/0000000008/ern-8k.txt",
)


def test_default_db_path_honors_env(monkeypatch, tmp_path):
    target = tmp_path / "custom.sqlite3"
    monkeypatch.setenv("QUANTIT_SPECIAL_SITUATIONS_DB", str(target))
    assert default_db_path() == target


def test_odd_lot_parser_extracts_price_expiry_and_clause():
    parsed = parse_odd_lot(_text("odd_lot_sc_to_i.txt"))
    assert parsed["offer_or_target_price"] == 12.50
    assert parsed["deadline"] == "2027-01-15"
    assert parsed["odd_lot_priority"] is True
    assert parsed["proration"] is True
    assert parsed["minimum_condition"] is True
    assert "fewer than 100" in parsed["odd_lot_clause"].lower() or "odd lot" in parsed["odd_lot_clause"].lower()


def test_html_odd_lot_range_uses_conservative_low():
    parsed = parse_filing(ODD_HTML)
    assert parsed is not None
    assert parsed["category"] == "odd_lot"
    assert parsed["offer_or_target_price"] == 8.00
    assert parsed["extracted"]["offer_price_high"] == 8.40
    assert parsed["deadline"] == "2027-02-02"


def test_tender_without_odd_lot_is_rejected():
    rows = scan_filings([PLAIN], scan_date=SCAN_DATE, quotes={"PLN": 18.0})
    assert len(rows) == 1
    assert rows[0]["status"] == "rejected"
    assert rows[0]["is_daily_pick"] is False


def test_merger_and_spinoff_and_index_parsers():
    merger = parse_merger(_text("merger_defm14a.txt"))
    assert merger["offer_or_target_price"] == 45.00
    assert merger["expected_close"] == "2027-03-31"
    assert "Agreement and Plan of Merger" in merger["deal_clause"]
    eightk = parse_filing(MERGER_8K)
    assert eightk["category"] == "merger_arb"
    assert eightk["offer_or_target_price"] == 22.00
    spin = parse_forced_selling(_text("spinoff_10_12b.txt"))
    assert spin["deadline"] == "2027-02-02"
    assert spin["concrete_catalyst"] is True
    assert "required to sell" in (spin["who_must_sell"] or "").lower() or "index" in (spin["who_must_sell"] or "").lower()
    idx = parse_filing(INDEX)
    assert idx["category"] == "forced_selling"
    assert idx["deadline"] == "2027-01-20"
    assert classify_filing("8-K", _text("irrelevant_8k.txt")) is None
    assert parse_filing(NOISE) is None


def test_friction_and_net_spread():
    friction = estimate_friction_usd("odd_lot", commission=0.0, ca_fee=25.0)
    assert friction == 25.0
    metrics = spread_metrics(category="odd_lot", market_price=10.0, offer_or_target_price=12.5, commission=0.0, ca_fee=25.0)
    assert metrics["shares"] == 99
    assert metrics["gross_spread_pct"] == pytest.approx(25.0)
    assert metrics["net_spread_usd"] == pytest.approx(12.5 * 99 - 10.0 * 99 - 25.0)
    assert metrics["net_spread_pct"] > 0
    missing = spread_metrics(category="merger_arb", market_price=None, offer_or_target_price=45.0)
    assert missing["gross_spread_pct"] is None
    assert "不计算价差" in missing["net_spread_note"]


def test_six_question_audit_and_daily_pick_quality():
    rows = scan_filings([ODD, MERGER, SPIN], scan_date=SCAN_DATE, quotes={"ABC": 10.0, "XYZ": 40.0, "PAR": 15.0})
    assert all(audit_complete(row["audit"]) for row in rows)
    picks = [row for row in rows if row["is_daily_pick"]]
    assert len(picks) == 1
    assert qualifies_daily_pick(picks[0])
    winner = select_daily_pick(rows)
    assert winner["id"] == picks[0]["id"]
    weak = dict(rows[0])
    weak["audit"] = {**weak["audit"], "q6_falsifying_evidence": ""}
    weak["status"] = "candidate"
    assert qualifies_daily_pick(weak) is False


def test_empty_day_does_not_pad(tmp_path):
    store = SpecialSituationsStore(tmp_path / "ss.sqlite3")
    result = refresh_special_situations(
        store, filings=[PLAIN, NOISE], quotes={"PLN": 18.0}, scan_date=SCAN_DATE, now=NOW,
        quote_lookup=lambda _t: None,
    )
    assert result["daily_pick"] is None
    assert result["empty_reason"] == EMPTY_DAY_NOTE
    digest = store.daily_digest(SCAN_DATE)
    assert digest["daily_pick"] is None
    assert digest["empty_reason"] == EMPTY_DAY_NOTE
    assert all(not row["is_daily_pick"] for row in digest["opportunities"])


def test_store_persists_scan_and_replaces_same_day(tmp_path):
    store = SpecialSituationsStore(tmp_path / "ss.sqlite3")
    first = refresh_special_situations(
        store, filings=[ODD], quotes={"ABC": 10.0}, scan_date=SCAN_DATE, now=NOW, quote_lookup=lambda _t: None,
    )
    assert first["daily_pick"]["ticker"] == "ABC"
    second = refresh_special_situations(
        store, filings=[MERGER], quotes={"XYZ": 40.0}, scan_date=SCAN_DATE, now=NOW, quote_lookup=lambda _t: None,
    )
    rows = store.query(scan_date=SCAN_DATE)
    assert [row["ticker"] for row in rows] == ["XYZ"]
    assert second["daily_pick"]["ticker"] == "XYZ"
    run = store.latest_scan(SCAN_DATE)
    assert run["opportunity_count"] == 1


def test_scan_without_user_agent_degrades(monkeypatch):
    monkeypatch.delenv("SEC_EDGAR_USER_AGENT", raising=False)
    monkeypatch.delenv("EDGAR_IDENTITY", raising=False)
    result = run_scan(scan_date=SCAN_DATE, now=NOW, quote_lookup=lambda _t: None)
    assert result["daily_pick"] is None
    assert result["empty_reason"] == EMPTY_DAY_NOTE
    assert result["user_agent_configured"] is False
    assert result["opportunity_count"] == 0


def test_atom_parser_reads_fixture_feed():
    payload = b"""<?xml version="1.0"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <title>SC TO-I - ABC Corporation (0000000001) (Filer)</title>
        <link href="https://www.sec.gov/Archives/edgar/data/1/0000000001/abc-index.html"/>
        <updated>2026-12-20T00:00:00-05:00</updated>
        <summary>Issuer tender offer</summary>
      </entry>
    </feed>
    """
    rows = parse_atom_entries(payload, "SC TO-I")
    assert rows[0]["company"] == "ABC Corporation"
    assert rows[0]["source_url"].startswith("https://www.sec.gov/")


def test_cli_scan_list_and_digest(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("QUANTIT_SPECIAL_SITUATIONS_DB", str(tmp_path / "cli.sqlite3"))
    store = SpecialSituationsStore()
    refresh_special_situations(
        store, filings=[ODD], quotes={"ABC": 10.0}, scan_date=SCAN_DATE, now=NOW, quote_lookup=lambda _t: None,
    )
    from quantit.cli import main

    monkeypatch.setattr("sys.argv", ["quantit", "special-situations", "list", "--date", SCAN_DATE])
    main()
    listed = capsys.readouterr().out
    assert "ABC" in listed
    monkeypatch.setattr("sys.argv", ["quantit", "special-situations", "daily-digest", "--date", SCAN_DATE])
    main()
    digest = capsys.readouterr().out
    assert "ABC" in digest
    assert "q1_market_price" in digest


def _client(tmp_path, monkeypatch) -> TestClient:
    import pandas as pd

    monkeypatch.setenv("QUANTIT_SPECIAL_SITUATIONS_DB", str(tmp_path / "api.sqlite3"))
    monkeypatch.setenv("QUANTIT_NEWS_POLICY", "0")
    monkeypatch.setenv("QUANTIT_OBSERVATORY", "0")
    monkeypatch.setenv("QUANTIT_RUNNER", "0")
    monkeypatch.setenv("QUANTIT_CLOSELOOP", "0")
    monkeypatch.setenv("QUANTIT_WATCHLIST", "0")

    class Provider(DataProvider):
        def fetch(self, symbol, start, end, interval: str = "1d"):
            dates = pd.date_range("2024-06-03", periods=3, freq="B")
            return pd.DataFrame(
                {"open": [1, 2, 3], "high": [2, 3, 4], "low": [0.5, 1, 2], "close": [1, 2, 3], "volume": [1, 1, 1]},
                index=dates,
            )

    registry = MarketRegistry()
    registry.register(USAdapter(provider=Provider()))
    registry.register(HKAdapter(provider=Provider()))
    registry.register(CNAdapter(provider=Provider()))
    session = create_session("sqlite:///:memory:")
    broker = PaperBroker(session, registry=registry, now=lambda: datetime(2024, 6, 10, 10, 0, 0))
    from quantit.api.app import create_app

    return TestClient(create_app(broker=broker, registry=registry))


def test_api_empty_db_and_filters(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    empty = client.get("/api/v1/special-situations")
    assert empty.status_code == 200
    body = empty.json()
    assert body["opportunities"] == []
    assert body["daily_pick"] is None
    assert "不触发模拟或实盘交易" in body["note"]
    store = SpecialSituationsStore(tmp_path / "api.sqlite3")
    refresh_special_situations(
        store, filings=[ODD, SPIN], quotes={"ABC": 10.0, "PAR": 12.0}, scan_date=SCAN_DATE, now=NOW,
        quote_lookup=lambda _t: None,
    )
    listed = client.get("/api/v1/special-situations?category=odd_lot").json()
    assert listed["total"] == 1
    assert listed["opportunities"][0]["ticker"] == "ABC"
    assert listed["daily_pick"]["audit"]["q1_market_price"]
    assert client.get("/api/v1/special-situations?category=macro").status_code == 422
    assert client.get("/api/v1/special-situations?status=open").status_code == 422


def test_api_refresh_offline_and_busy(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    monkeypatch.delenv("SEC_EDGAR_USER_AGENT", raising=False)
    monkeypatch.delenv("EDGAR_IDENTITY", raising=False)
    refresh = client.post("/api/v1/special-situations/refresh")
    assert refresh.status_code == 200
    payload = refresh.json()
    assert payload["daily_pick"] is None
    assert payload["empty_reason"] == EMPTY_DAY_NOTE
    monkeypatch.setattr(SpecialSituationsWorker, "refresh", lambda self, **_k: {"busy": True})
    assert client.post("/api/v1/special-situations/refresh").json() == {"busy": True}


def test_startup_does_not_require_existing_db(tmp_path, monkeypatch):
    missing = tmp_path / "missing-dir" / "special_situations.sqlite3"
    monkeypatch.setenv("QUANTIT_SPECIAL_SITUATIONS_DB", str(missing))
    client = _client(tmp_path, monkeypatch)
    # _client overwrites the env path; call GET after pointing at a nested missing file.
    monkeypatch.setenv("QUANTIT_SPECIAL_SITUATIONS_DB", str(missing))
    from quantit.api.special_situations import attach_special_situations_routes
    from fastapi import FastAPI

    app = FastAPI()
    attach_special_situations_routes(app, None)
    with TestClient(app) as isolated:
        response = isolated.get("/api/v1/special-situations")
        assert response.status_code == 200
        assert response.json()["daily_pick"] is None
