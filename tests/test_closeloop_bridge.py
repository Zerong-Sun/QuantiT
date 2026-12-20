"""Closeloop API bridge: fixture research vs dump-only ``cl`` orders."""

from __future__ import annotations

from datetime import datetime

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from closeloop.data.ingest import ingest
from closeloop.loop.book import TargetBook
from closeloop.loop.worker import LoopWorker
from quantit.api.closeloop_bridge import apply_target_book
from quantit.data.provider import DataProvider
from quantit.markets.cl import CLAdapter
from quantit.markets.cn import CNAdapter
from quantit.markets.hk import HKAdapter
from quantit.markets.registry import MarketRegistry
from quantit.markets.us import USAdapter
from quantit.paper.broker import PaperBroker
from quantit.paper.db import create_session


def _ohlcv(n: int = 3, start: str = "2024-06-03", start_price: float = 100.0) -> pd.DataFrame:
    dates = pd.date_range(start, periods=n, freq="B")
    prices = [start_price + i for i in range(n)]
    return pd.DataFrame(
        {
            "open": prices,
            "high": [p + 1 for p in prices],
            "low": [p - 1 for p in prices],
            "close": prices,
            "volume": [1_000_000.0] * n,
        },
        index=dates,
    )


class FakeProvider(DataProvider):
    def __init__(self, frames: dict[str, pd.DataFrame]) -> None:
        self.frames = frames

    def fetch(self, symbol, start, end, interval: str = "1d") -> pd.DataFrame:
        if symbol not in self.frames:
            raise ValueError(f"No data returned for {symbol}")
        return self.frames[symbol].copy()


def _paper_registry() -> MarketRegistry:
    registry = MarketRegistry()
    registry.register(USAdapter(provider=FakeProvider({"AAPL": _ohlcv(start_price=100.0)})))
    registry.register(HKAdapter(provider=FakeProvider({"0700.HK": _ohlcv(start_price=300.0)})))
    registry.register(CNAdapter(provider=FakeProvider({"600519.SS": _ohlcv(start_price=10.0)})))
    return registry


def _dump(tmp_path, n: int = 40) -> tuple[MarketRegistry, object]:
    csv_dir = tmp_path / "csv"
    csv_dir.mkdir()
    dates = pd.bdate_range(end="2024-06-07", periods=n)
    for j, inst in enumerate(("SH600000", "SZ000001")):
        close = 10.0 + j + 0.02 * pd.RangeIndex(n)
        pd.DataFrame(
            {
                "date": dates,
                "open": close,
                "high": close + 0.3,
                "low": close - 0.3,
                "close": close,
                "volume": 1_000_000,
            }
        ).to_csv(csv_dir / f"{inst}.csv", index=False)
    dest = tmp_path / "qlib_cn"
    ingest(dest=dest, from_csv=csv_dir, add_cap=False)
    registry = _paper_registry()
    registry.register(CLAdapter(data_dir=dest))
    return registry, dest


def test_fixture_step_does_not_order_cl(tmp_path) -> None:
    from quantit.api.app import create_app

    registry = _paper_registry()
    session = create_session("sqlite:///:memory:")
    broker = PaperBroker(session, registry=registry, now=lambda: datetime(2024, 6, 10, 10, 0, 0))
    worker = LoopWorker(artifacts_dir=tmp_path, force_fixture=True)
    app = create_app(broker=broker, registry=registry, closeloop_worker=worker)
    client = TestClient(app)
    before = {a["market_id"]: a["cash"] for a in client.get("/api/v1/accounts").json()}
    body = client.post("/api/v1/closeloop/step").json()
    assert body["source"] == "fixture"
    assert body["can_trade"] is False
    assert body.get("fills") == []
    after = {a["market_id"]: a["cash"] for a in client.get("/api/v1/accounts").json()}
    assert after["us"] == pytest.approx(before["us"])
    assert after["hk"] == pytest.approx(before["hk"])
    assert after["cn"] == pytest.approx(before["cn"])
    assert body["last_alpha"] is not None
    lib = client.get("/api/v1/closeloop/library").json()
    assert isinstance(lib, list)
    status = client.get("/api/v1/closeloop/status").json()
    assert "cl_equity" in status
    assert status["cl_currency"] == "CNY"
    stopped = client.post("/api/v1/closeloop/stop").json()
    assert stopped["running"] is False


def test_apply_target_book_only_touches_cl(tmp_path) -> None:
    registry, _dest = _dump(tmp_path)
    session = create_session("sqlite:///:memory:")
    broker = PaperBroker(session, registry=registry, now=lambda: datetime(2024, 6, 10, 10, 0, 0))
    broker.ensure_accounts()
    us_cash = broker.get_account("us").cash
    us_book_cash = broker.get_account("us_book").cash
    hk_cash = broker.get_account("hk").cash
    hk_theme_cash = broker.get_account("hk_theme").cash
    cn_cash = broker.get_account("cn").cash
    cn_etf_cash = broker.get_account("cn_etf").cash
    book = TargetBook(weights={"SH600000": 1.0}, alpha_id="006", rationale="test cl")
    fills = apply_target_book(broker, book, gate_passed=True)
    assert fills
    assert all(f["status"] in {"filled", "rejected"} for f in fills)
    assert broker.get_account("us").cash == pytest.approx(us_cash)
    assert broker.get_account("us_book").cash == pytest.approx(us_book_cash)
    assert broker.get_account("hk").cash == pytest.approx(hk_cash)
    assert broker.get_account("hk_theme").cash == pytest.approx(hk_theme_cash)
    assert broker.get_account("cn").cash == pytest.approx(cn_cash)
    assert broker.get_account("cn_etf").cash == pytest.approx(cn_etf_cash)
    pos = broker.get_position("cl", "SH600000")
    assert pos is not None and pos.quantity >= 100
    assert broker.get_account("cl").cash < 1_000_000.0
    first_qty = pos.quantity
    again = apply_target_book(broker, book, gate_passed=True)
    assert broker.get_position("cl", "SH600000").quantity == first_qty
    assert all(f["side"] != "buy" or f["status"] == "rejected" for f in again)


def test_apply_target_book_no_orders_when_gate_not_passed(tmp_path) -> None:
    """Direct apply_target_book is fail-closed unless gate_passed=True."""
    registry, _dest = _dump(tmp_path)
    session = create_session("sqlite:///:memory:")
    broker = PaperBroker(session, registry=registry, now=lambda: datetime(2024, 6, 10, 10, 0, 0))
    broker.ensure_accounts()
    us_cash = broker.get_account("us").cash
    us_book_cash = broker.get_account("us_book").cash
    hk_cash = broker.get_account("hk").cash
    hk_theme_cash = broker.get_account("hk_theme").cash
    cn_cash = broker.get_account("cn").cash
    cn_etf_cash = broker.get_account("cn_etf").cash
    cl_cash = broker.get_account("cl").cash
    book = TargetBook(weights={"SH600000": 1.0}, alpha_id="006", rationale="gate fail")
    fills = apply_target_book(broker, book, gate_passed=False)
    assert fills == []
    assert broker.get_position("cl", "SH600000") is None
    assert broker.list_positions("cl") == []
    assert broker.get_account("cl").cash == pytest.approx(cl_cash)
    assert broker.get_account("us").cash == pytest.approx(us_cash)
    assert broker.get_account("us_book").cash == pytest.approx(us_book_cash)
    assert broker.get_account("hk").cash == pytest.approx(hk_cash)
    assert broker.get_account("hk_theme").cash == pytest.approx(hk_theme_cash)
    assert broker.get_account("cn").cash == pytest.approx(cn_cash)
    assert broker.get_account("cn_etf").cash == pytest.approx(cn_etf_cash)


def test_sidecar_empty_inbox_does_not_rotate(tmp_path) -> None:
    from quantit.api.app import create_app

    registry = _paper_registry()
    session = create_session("sqlite:///:memory:")
    broker = PaperBroker(session, registry=registry, now=lambda: datetime(2024, 6, 10, 10, 0, 0))
    worker = LoopWorker(artifacts_dir=tmp_path, force_fixture=True)
    app = create_app(broker=broker, registry=registry, closeloop_worker=worker)
    client = TestClient(app)
    body = client.post("/api/v1/closeloop/sidecar").json()
    assert body["processed"] == 0
    assert body.get("last_alpha") is None


def test_dump_step_can_trade_when_gates_pass(tmp_path, monkeypatch) -> None:
    from quantit.api.app import create_app
    from closeloop.loop.book import TargetBook
    from closeloop.validate.gates import GateReport

    registry, dest = _dump(tmp_path)
    session = create_session("sqlite:///:memory:")
    broker = PaperBroker(session, registry=registry, now=lambda: datetime(2024, 6, 10, 10, 0, 0))
    worker = LoopWorker(artifacts_dir=tmp_path / "art", data_dir=dest, force_fixture=False)
    fake = GateReport(True, 0.05, 1.0, 0.02, 0.1, [])
    monkeypatch.setattr("closeloop.loop.worker.evaluate_spec", lambda *a, **k: fake)
    monkeypatch.setattr(
        "closeloop.loop.worker.target_book_from_factor",
        lambda *a, **k: TargetBook(weights={"SH600000": 1.0}, alpha_id="006", rationale="mock"),
    )
    app = create_app(broker=broker, registry=registry, closeloop_worker=worker)
    client = TestClient(app)
    us_before = broker.get_account("us").cash
    body = client.post("/api/v1/closeloop/step").json()
    assert body.get("last_error") in (None, "")
    assert body["source"] == "qlib_dump"
    assert body["can_trade"] is True
    assert "cl_equity" in body
    assert broker.get_account("us").cash == pytest.approx(us_before)
    assert body.get("fills")
    assert broker.get_position("cl", "SH600000") is not None


def test_stale_dump_cannot_place_current_orders(tmp_path, monkeypatch) -> None:
    from quantit.api.app import create_app
    from closeloop.validate.gates import GateReport

    registry, dest = _dump(tmp_path)
    broker = PaperBroker(
        create_session("sqlite:///:memory:"), registry,
        now=lambda: datetime(2024, 10, 20),
    )
    worker = LoopWorker(artifacts_dir=tmp_path/"art", data_dir=dest, force_fixture=False)
    monkeypatch.setattr("closeloop.loop.worker.evaluate_spec", lambda *a, **k: GateReport(True, .05, 1, .02, .1, []))
    monkeypatch.setattr("closeloop.loop.worker.target_book_from_factor", lambda *a, **k: TargetBook(
        weights={"SH600000": 1.0}, alpha_id="006", rationale="stale test",
    ))
    client = TestClient(create_app(broker=broker, registry=registry, closeloop_worker=worker))
    result = client.post("/api/v1/closeloop/step").json()
    assert result["source"] == "qlib_dump"
    assert result["data_fresh"] is False
    assert result["can_trade"] is False
    assert result["fills"] == []
    worker._step_and_notify()
    assert broker.list_orders("cl") == []


def test_dump_step_no_fills_when_gates_fail(tmp_path, monkeypatch) -> None:
    """Paper / Closeloop step: gate fail (no passed factors) ⇒ empty ``cl`` fills.

    Guarded entrypoints are ``LoopWorker._step_and_notify`` (``on_target``) and
    ``POST /api/v1/closeloop/step``. ``apply_target_book`` is also fail-closed
    unless ``gate_passed=True``; this test locks the path paper trading actually uses.
    """
    from quantit.api.app import create_app
    from closeloop.validate.gates import GateReport

    registry, dest = _dump(tmp_path)
    session = create_session("sqlite:///:memory:")
    broker = PaperBroker(session, registry=registry, now=lambda: datetime(2024, 6, 10, 10, 0, 0))
    worker = LoopWorker(artifacts_dir=tmp_path / "art", data_dir=dest, force_fixture=False)
    fake = GateReport(False, 0.0, 0.1, -0.01, 0.5, ["|IC mean| 0.0000 < 0.02"])
    monkeypatch.setattr("closeloop.loop.worker.evaluate_spec", lambda *a, **k: fake)
    app = create_app(broker=broker, registry=registry, closeloop_worker=worker)
    client = TestClient(app)
    us_cash = broker.get_account("us").cash
    us_book_cash = broker.get_account("us_book").cash
    hk_cash = broker.get_account("hk").cash
    hk_theme_cash = broker.get_account("hk_theme").cash
    cn_cash = broker.get_account("cn").cash
    cn_etf_cash = broker.get_account("cn_etf").cash
    cl_cash = broker.get_account("cl").cash
    body = client.post("/api/v1/closeloop/step").json()
    assert body.get("last_error") in (None, "")
    assert body["source"] == "qlib_dump"
    assert body["can_trade"] is True
    assert body["passed"] is False
    assert body.get("target") is None
    assert body.get("fills") == []
    assert broker.get_position("cl", "SH600000") is None
    assert broker.list_positions("cl") == []
    assert broker.get_account("cl").cash == pytest.approx(cl_cash)
    assert broker.get_account("us").cash == pytest.approx(us_cash)
    assert broker.get_account("us_book").cash == pytest.approx(us_book_cash)
    assert broker.get_account("hk").cash == pytest.approx(hk_cash)
    assert broker.get_account("hk_theme").cash == pytest.approx(hk_theme_cash)
    assert broker.get_account("cn").cash == pytest.approx(cn_cash)
    assert broker.get_account("cn_etf").cash == pytest.approx(cn_etf_cash)


def test_markets_include_cl_when_adapter_registered(tmp_path) -> None:
    from quantit.api.app import create_app

    registry, dest = _dump(tmp_path)
    session = create_session("sqlite:///:memory:")
    broker = PaperBroker(session, registry=registry, now=lambda: datetime(2024, 6, 10, 10, 0, 0))
    worker = LoopWorker(artifacts_dir=tmp_path / "art", data_dir=dest, force_fixture=False)
    app = create_app(broker=broker, registry=registry, closeloop_worker=worker)
    client = TestClient(app)
    ids = {m["id"] for m in client.get("/api/v1/markets").json()}
    assert "cl" in ids
    cl = next(m for m in client.get("/api/v1/markets").json() if m["id"] == "cl")
    assert cl["venue"] == "cl"
    assert cl["strategy_id"] == "closeloop"
    assert cl["currency"] == "CNY"


def test_background_loop_books_cl_once_per_day(tmp_path, monkeypatch) -> None:
    import time

    from quantit.api.app import create_app
    from closeloop.loop.book import TargetBook
    from closeloop.validate.gates import GateReport

    registry, dest = _dump(tmp_path)
    session = create_session("sqlite:///:memory:")
    broker = PaperBroker(session, registry=registry, now=lambda: datetime(2024, 6, 10, 10, 0, 0))
    worker = LoopWorker(
        artifacts_dir=tmp_path / "art",
        data_dir=dest,
        force_fixture=False,
        interval_sec=0.05,
    )
    fake = GateReport(True, 0.05, 1.0, 0.02, 0.1, [])
    monkeypatch.setattr("closeloop.loop.worker.evaluate_spec", lambda *a, **k: fake)
    monkeypatch.setattr(
        "closeloop.loop.worker.target_book_from_factor",
        lambda *a, **k: TargetBook(weights={"SH600000": 1.0}, alpha_id="006", rationale="mock"),
    )
    create_app(broker=broker, registry=registry, closeloop_worker=worker)
    worker.start_background()
    try:
        # A cold Qlib/MLflow import can take several seconds on the research runtime.
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            pos = broker.get_position("cl", "SH600000")
            if pos is not None and pos.quantity >= 100:
                break
            time.sleep(0.05)
        pos = broker.get_position("cl", "SH600000")
        assert pos is not None and pos.quantity >= 100
        qty = pos.quantity
        time.sleep(0.15)
        assert broker.get_position("cl", "SH600000").quantity == qty
    finally:
        worker.stop()
