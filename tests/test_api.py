"""API tests for the paper terminal (no network)."""

from __future__ import annotations

from datetime import datetime

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from quantit.data.provider import DataProvider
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


def _registry() -> MarketRegistry:
    registry = MarketRegistry()
    registry.register(USAdapter(provider=FakeProvider({"AAPL": _ohlcv(start_price=100.0)})))
    registry.register(HKAdapter(provider=FakeProvider({"0700.HK": _ohlcv(start_price=300.0)})))
    registry.register(CNAdapter(provider=FakeProvider({"600519.SS": _ohlcv(start_price=10.0)})))
    return registry


@pytest.fixture
def client() -> TestClient:
    from quantit.api.app import create_app

    registry = _registry()
    session = create_session("sqlite:///:memory:")
    broker = PaperBroker(session, registry=registry, now=lambda: datetime(2024, 6, 10, 10, 0, 0))
    app = create_app(broker=broker, registry=registry)
    return TestClient(app)


class TestMarketRoutes:
    def test_lists_registered_markets(self, client: TestClient) -> None:
        data = client.get("/api/v1/markets").json()
        ids = {m["id"] for m in data}
        assert {"us", "us_book", "hk", "hk_theme", "cn", "cn_etf"} <= ids
        assert "cl" not in ids
        us = next(m for m in data if m["id"] == "us")
        assert us["currency"] == "USD"
        assert us["timezone"] == "America/New_York"
        assert us["venue"] == "us"
        assert us["strategy_id"] == "tsmom"
        us_book = next(m for m in data if m["id"] == "us_book")
        assert us_book["venue"] == "us"
        assert us_book["strategy_id"] == "us_book"
        hk_theme = next(m for m in data if m["id"] == "hk_theme")
        assert hk_theme["venue"] == "hk"
        cn_etf = next(m for m in data if m["id"] == "cn_etf")
        assert cn_etf["venue"] == "cn"

    def test_search_and_instrument(self, client: TestClient) -> None:
        hits = client.get("/api/v1/search", params={"market": "us", "q": "aap"}).json()
        assert any(h["symbol"] == "AAPL" for h in hits)
        inst = client.get("/api/v1/instrument", params={"market": "us", "symbol": "aapl"}).json()
        assert inst["symbol"] == "AAPL"
        assert inst["lot_size"] == 1

    def test_hk_and_cn_instrument_names(self, client: TestClient) -> None:
        hk = client.get("/api/v1/instrument", params={"market": "hk", "symbol": "700"}).json()
        assert hk["symbol"] == "0700.HK"
        assert hk["name"] == "Tencent"
        cn = client.get("/api/v1/instrument", params={"market": "cn", "symbol": "600519"}).json()
        assert cn["symbol"] == "600519.SS"
        assert cn["name"] == "Kweichow Moutai"

    def test_bars_and_quote(self, client: TestClient) -> None:
        bars = client.get(
            "/api/v1/bars",
            params={
                "market": "us",
                "symbol": "AAPL",
                "interval": "1d",
                "start": "2024-06-01",
                "end": "2024-06-10",
            },
        ).json()
        assert len(bars) == 3
        assert {"time", "open", "high", "low", "close", "volume"} <= set(bars[0])
        quote = client.get("/api/v1/quote", params={"market": "us", "symbol": "AAPL"}).json()
        assert quote["last"] == pytest.approx(102.0)
        assert quote["delayed"] is True


class TestTradingRoutes:
    def test_accounts_seeded(self, client: TestClient) -> None:
        accounts = client.get("/api/v1/accounts").json()
        assert {a["market_id"] for a in accounts} == {"us", "us_book", "hk", "hk_theme", "cn", "cn_etf"}
        by_id = {a["market_id"]: a for a in accounts}
        assert by_id["us"]["cash"] == pytest.approx(100_000)
        assert by_id["us_book"]["cash"] == pytest.approx(100_000)
        assert by_id["hk"]["cash"] == pytest.approx(1_000_000)
        assert by_id["hk_theme"]["cash"] == pytest.approx(1_000_000)
        assert by_id["cn"]["cash"] == pytest.approx(1_000_000)
        assert by_id["cn_etf"]["cash"] == pytest.approx(1_000_000)

    def test_place_order_and_blotter(self, client: TestClient) -> None:
        resp = client.post(
            "/api/v1/orders",
            json={"market": "us", "symbol": "AAPL", "side": "buy", "quantity": 10},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "filled"
        positions = client.get("/api/v1/positions").json()
        assert positions[0]["symbol"] == "AAPL"
        assert positions[0]["quantity"] == 10
        trades = client.get("/api/v1/trades").json()
        assert len(trades) == 1
        orders = client.get("/api/v1/orders").json()
        assert orders[0]["id"] == body["id"]

    def test_hk_blotter_includes_company_name(self, client: TestClient) -> None:
        resp = client.post(
            "/api/v1/orders",
            json={"market": "hk", "symbol": "0700.HK", "side": "buy", "quantity": 100},
        )
        assert resp.status_code == 200
        assert resp.json()["name"] == "Tencent"
        positions = client.get("/api/v1/positions").json()
        assert positions[0]["name"] == "Tencent"
        trades = client.get("/api/v1/trades").json()
        assert trades[0]["name"] == "Tencent"

    def test_unknown_market_404(self, client: TestClient) -> None:
        resp = client.get("/api/v1/quote", params={"market": "jp", "symbol": "7203"})
        assert resp.status_code == 404

    def test_health(self, client: TestClient) -> None:
        assert client.get("/api/health").json() == {"status": "ok"}

    def test_ui_is_served_at_root(self, client: TestClient) -> None:
        resp = client.get("/")
        assert resp.status_code == 200
        assert "text/html" in resp.headers.get("content-type", "")
        assert b"QuantiT" in resp.content

    def test_research_route_serves_html(self, client: TestClient) -> None:
        resp = client.get("/research")
        assert resp.status_code == 200
        assert "text/html" in resp.headers.get("content-type", "")

    def test_desk_route_can_be_opened_directly(self, client: TestClient) -> None:
        resp = client.get("/desk")
        assert resp.status_code == 200
        assert "text/html" in resp.headers.get("content-type", "")
        assert b"QuantiT" in resp.content


class TestStrategyExperimentRoutes:
    def test_missing_report_is_an_empty_research_state(self, client, monkeypatch, tmp_path):
        monkeypatch.setenv("QUANTIT_EXPERIMENT_REPORT", str(tmp_path / "absent.json"))
        result = client.get("/api/v1/closeloop/experiments")
        assert result.status_code == 200
        assert result.json() == {"strategies": [], "automatic_trading": False}

    def test_report_cannot_authorize_trading(self, client, monkeypatch, tmp_path):
        import json

        path = tmp_path / "report.json"
        path.write_text(json.dumps({"strategies": [{"id": "test", "automatic_trading": True,
                                                    "portfolio": {}, "test": {}, "ic": {}, "double_cost_test": {},
                                                    "folds": [], "gate_reasons": [], "promotion_blockers": [],
                                                    "promotion_eligible": True}],
                                    "automatic_trading": True, "output_dir": "/private/model"}))
        monkeypatch.setenv("QUANTIT_EXPERIMENT_REPORT", str(path))
        result = client.get("/api/v1/closeloop/experiments").json()
        assert result["automatic_trading"] is False
        assert result["strategies"][0]["promotion_eligible"] is False
        assert result["strategies"][0]["mode"] == "shadow"
        assert "output_dir" not in result
        assert client.post("/api/v1/closeloop/experiments").status_code == 405

    def test_corrupt_report_is_explicit_error(self, client, monkeypatch, tmp_path):
        path = tmp_path / "corrupt.json"
        path.write_text("{")
        monkeypatch.setenv("QUANTIT_EXPERIMENT_REPORT", str(path))
        result = client.get("/api/v1/closeloop/experiments")
        assert result.status_code == 503
        assert "不可读" in result.json()["detail"]
        path.write_text('{"strategies":[{"id":"incomplete"}]}')
        assert client.get("/api/v1/closeloop/experiments").status_code == 503


def test_paused_etf_stays_visible_but_cannot_be_forced(client):
    before = client.get("/api/v1/accounts").json()
    assert any(book["market_id"] == "cn_etf" for book in before)
    snap = client.get("/api/v1/runner").json()
    assert "cn_etf" in snap["paused_strategies"]
    assert "cn_etf" not in snap["auto_books"]
    for force in ("true", "false"):
        assert client.post("/api/v1/runner/tick?market=cn_etf&force="+force).status_code == 409
    assert client.get("/api/v1/accounts").json() == before


def test_old_catalog_cannot_restore_retired_candidates(tmp_path):
    import json
    from quantit.api.factor_lab import signature, snapshot

    data = {"strategies": [{"id": key, "name": key} for key in (
        "cn_reversal", "hk_reversal", "industry_reversal", "us_reversal", "daily_momentum_20",
        "daily_alpha158_lgbm_h5", "us_mom")],
        "factors": [{"id": "alpha158_feature", "name": "Alpha158 feature"}]}
    (tmp_path / "catalog.json").write_text(json.dumps(data))
    result = json.loads(snapshot(tuple(signature(tmp_path)))[0])
    assert [s["id"] for s in result["strategies"]] == ["us_mom"]
    assert result["factors"] == data["factors"]


def test_archived_models_keep_losses_without_fresh_targets(client, tmp_path, monkeypatch):
    import json
    path = tmp_path / "experiment.json"
    path.write_text(json.dumps({"strategies": [{
        "id": "momentum_60", "latest_ranking": ["ABC"], "latest_signal_date": "2026-12-01",
        "portfolio": {}, "test": {"net_return": -0.3}, "ic": {}, "double_cost_test": {},
        "folds": [], "gate_reasons": [], "promotion_blockers": [],
    }]}))
    monkeypatch.setenv("QUANTIT_EXPERIMENT_REPORT", str(path))
    item = client.get("/api/v1/closeloop/experiments").json()["strategies"][0]
    assert item["mode"] == "archived"
    assert item["test"]["net_return"] == -0.3
    assert not item["latest_ranking"] and item["latest_signal_date"] is None
