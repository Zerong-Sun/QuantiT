"""Offline contracts for the four-area terminal and observation-only signals."""
import json
import re
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from quantit.api import watchlist_signals as watch
from quantit.api.frontend import mount_frontend
from scripts.run_history_service import require_download


@pytest.fixture
def setup(tmp_path, monkeypatch):
    index = pd.bdate_range("2026-01-01", periods=90)
    frame = pd.DataFrame({k: np.linspace(90, 110, 90) for k in ["open","high","low","close","volume"]}, index=index)
    adapter = SimpleNamespace(normalize_symbol=str.upper, timezone="Asia/Shanghai", market_id="cn",
                              fetch_bars=lambda *args: frame)
    registry = SimpleNamespace(get=lambda market: adapter)
    monkeypatch.setattr(watch, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(watch, "_choose_bars", lambda *args: (frame, "fixture", []))
    app = FastAPI()
    watch.attach_watchlist_signal_routes(app, registry)
    return TestClient(app), frame, adapter


def test_universe_and_deep_links(setup):
    client, _, _ = setup
    root = Path(__file__).resolve().parents[1]
    source = (root / "web/src/data/poly60Sg41Watchlist.ts").read_text()
    rows = re.findall(r'symbol: "([^"]+)", name: ".*?", market: ".*?", book: "([^"]+)"', source)
    assert sorted({(m, s) for s, m in rows}) == [tuple(v) for v in client.app.state.scanner.universe]
    assert len(set(rows)) == 123
    mount_frontend(client.app)
    for route in ["/", "/runtime", "/watchlist", "/desk", "/indices", "/history", "/portfolio", "/research", "/observatory", "/library", "/coverage", "/compare", "/special-situations", "/fundamentals"]:
        assert client.get(route).status_code == 200


@pytest.mark.parametrize("gap,expected", [(1.5, "buy"), (-5, "sell"), (0, "none")])
def test_signal_thresholds_chart_and_cache(setup, monkeypatch, gap, expected):
    client, frame, adapter = setup
    frame["close"] = 100.
    monkeypatch.setattr(watch, "polynomial_regression", lambda close, *a: close)
    monkeypatch.setattr(watch, "savitzky_golay", lambda close, *a, **kw: close + gap)
    url = "/api/v1/watchlist/"
    params = {"market":"cn","symbol":"000333.SZ"}
    item = client.get(url+"signals", params=params).json()["item"]
    assert item["action"] == expected and item["change"] == "持续"
    chart = client.get(url+"chart", params=params).json()
    assert chart["bars"][-1]["time"] == item["asof"]
    assert chart["series"][1]["points"][-1]["value"] == item["sg"]
    assert client.get(url+"snapshot").json()["items"][0]["action"] == expected
    adapter.fetch_bars = lambda *args: pytest.fail("fresh cache must skip network")
    assert client.get(url+"signals", params=params).json()["item"]["cached"]


def test_real_trendlines_and_insufficient_history(setup):
    client, frame, _ = setup
    url = "/api/v1/watchlist/chart?market=cn&symbol=000333.SZ"
    result = client.get(url).json()
    assert result["error"] is None and len(result["series"]) == 2
    assert result["gap"] == pytest.approx((result["sg"]-result["poly"])/result["close"])
    frame.drop(frame.index[30:], inplace=True)
    assert client.get(url).json()["error"]
    assert client.get("/api/v1/watchlist/chart?market=us&symbol=UNKNOWN").status_code == 404


def test_empty_download_keeps_ledger():
    with pytest.raises(RuntimeError, match="rate limited"):
        require_download({"symbols":{"X":{"error":"rate limited"}}})
    require_download({"symbols":{"X":{"error":"missing"}, "Y":{"file":"y.parquet"}}})


def test_rate_limit_stops_queue(tmp_path, monkeypatch):
    import yfinance
    from scripts.run_history_service import download_cycle
    calls = []
    def reject(symbol):
        calls.append(symbol)
        raise ValueError("Too Many Requests. Rate limited.")
    monkeypatch.setattr(yfinance, "Ticker", reject)
    with pytest.raises(RuntimeError, match="Rate limited"):
        download_cycle(tmp_path, {s:"us" for s in "XYZ"}, "2026-07-01", "2026-07-02")
    assert len(calls) == 1
    assert len(json.loads((tmp_path/"manifest.json").read_text())["symbols"]) == 1


def test_rolling_fit_matches_reference_and_is_causal():
    from quantit.analysis.trendlines import polynomial_regression
    prices = pd.Series(np.random.default_rng(19).normal(40, 3, 140))
    for window in (41, 60):
        actual = polynomial_regression(prices, window, 2)
        expected = prices.rolling(window).apply(
            lambda y: np.polyval(np.polyfit(np.arange(window), y, 2), window-1), raw=True)
        np.testing.assert_allclose(actual, expected, rtol=1e-10, equal_nan=True)
        assert polynomial_regression(prices[:100],window,2).iloc[-1] == pytest.approx(actual.iloc[99])


def test_store_dedup_fallback_and_source_isolation(tmp_path, monkeypatch):
    from quantit.data import daily_store as ds
    monkeypatch.setattr(ds, "cutoff", lambda market: pd.Timestamp("2026-07-02"))
    store = ds.DailyStore(tmp_path/"daily.sqlite3")
    frame = pd.DataFrame({key: [2.,3.,5.] for key in ds.COLUMNS}, index=pd.date_range("2026-07-01", periods=3))
    calls = []
    def failed():
        calls.append(1)
        raise ValueError("unavailable")
    monkeypatch.setattr(ds, "sources", lambda *_: [("broken","test",failed),("second","qfq",lambda:frame)])
    provider = ds.DailyReader("us",None,store)
    for _ in range(2):
        bars = provider.fetch("JNJ","2026-06-30","2026-07-03")
        assert len(bars) == 2 and bars.attrs["source"] == "second"
    assert len(calls) == 1
    store.save("us","JNJ","second","qfq",frame.iloc[:1])
    store.save("us","JNJ","other","separate",frame.iloc[:1] * 5)
    assert store.read("us","JNJ").close.tolist() == [2.,3.]
    assert store.read("us","JNJ",limit=1).close.tolist() == [3.]
    assert len(store.summary()) == 2
    assert store.read("hk","JNJ") is None


def test_cutoff_excludes_unfinished_and_weekend():
    from quantit.data.daily_store import cutoff
    from datetime import datetime, timezone
    assert cutoff("us",datetime(2026,12,15,11,tzinfo=timezone.utc)) == pd.Timestamp("2026-12-14")
    assert cutoff("cn",datetime(2026,12,15,11,tzinfo=timezone.utc)) == pd.Timestamp("2026-12-15")
    assert cutoff("hk",datetime(2026,12,13,11,tzinfo=timezone.utc)) == pd.Timestamp("2026-12-11")


def test_watchlist_does_not_refresh_unchanged_holiday_closes(setup, monkeypatch):
    pytest.importorskip("exchange_calendars")
    client, _, _ = setup
    scanner = client.app.state.scanner
    scanner.universe = [next(pair for pair in scanner.universe if pair[0] == venue)
                        for venue in ("hk", "us")]
    versions = {(venue, symbol): ("2026-12-24", "frozen") for venue, symbol in scanner.universe}
    monkeypatch.setattr(watch, "source_versions", lambda store: versions)
    monkeypatch.setattr(watch, "latest_snapshot", lambda method: [
        dict(market=v, symbol=s, asof=day, stamp=stamp) for (v, s), (day, stamp) in versions.items()
    ])
    christmas = pd.Timestamp("2026-12-25")
    monkeypatch.setattr("quantit.data.daily_store.cutoff", lambda venue: christmas)
    assert watch.display_cutoff("cn") == christmas
    scanner.start()
    assert scanner.skipped == 2 and not scanner.running
    url = "/api/v1/watchlist/snapshot"
    rows = client.get(url).json()["items"]
    assert len(rows) == 2 and not any(row["stale"] for row in rows)
    monkeypatch.setattr("quantit.data.daily_store.cutoff", lambda venue: pd.Timestamp("2026-12-28"))
    assert all(row["stale"] for row in client.get(url).json()["items"])


def test_recomputing_watch_signal_on_holiday_reuses_daily_bars(tmp_path, monkeypatch):
    pytest.importorskip("exchange_calendars")
    from quantit.data import daily_store as ds
    monkeypatch.setattr(ds, "cutoff", lambda venue: pd.Timestamp("2026-12-25"))
    monkeypatch.setattr(ds, "sources", lambda *_: pytest.fail("unexpected holiday download"))
    store = ds.DailyStore(tmp_path/"daily.sqlite3")
    frame = pd.DataFrame({k: [2., 3.] for k in ds.COLUMNS}, index=pd.date_range("2026-12-23", periods=2))
    for market, symbol in [("hk", "0700.HK"), ("us", "AAPL")]:
        store.save(market, symbol, "fixture", "qfq", frame)
        bars = ds.DailyReader(market, None, store).fetch(symbol, "2026-12-23", "2026-12-26")
        assert bars.index[-1] == pd.Timestamp("2026-12-24")


def test_retired_instrument_is_archived_without_padding(tmp_path,monkeypatch):
    from scripts import run_history_service as svc
    from quantit.paper.history_data import digest
    prior = tmp_path/"before"
    prior.mkdir()
    path = prior/"601059.SS.parquet"
    pd.DataFrame({"close":[1.,2.]},index=pd.to_datetime(["2026-06-30","2026-10-19"])).to_parquet(path)
    (prior/"manifest.json").write_text(json.dumps({"symbols":{"601059.SS":{"sha256":digest(path)}}}))
    monkeypatch.setattr(svc,"download",lambda *args: {"symbols":{"SPY":{"file":"SPY.parquet"}}})
    target = tmp_path/"next"
    target.mkdir()
    report = svc.download_cycle(target,{"SPY":"us","601059.SS":"cn"},"2026-07-01","2026-12-15")
    assert report["symbols"]["601059.SS"]["last"] == "2026-06-30"
    assert len(pd.read_parquet(target/path.name)) == 1


def test_study_purges_forward_labels_and_does_not_trade():
    from quantit.research.trend_screen import compare
    rng = np.random.default_rng(13)
    data = pd.DataFrame({"open": 100+rng.normal(size=600), "close":100+rng.normal(size=600)},
                        index=pd.bdate_range("2022-01-01", periods=600))
    study = compare(data, 20)
    assert len(study["rows"]) == 5 and study["early"]+study["late"] == 600-199-21-21
    assert study["end"] == str(data.index[-22].date())
    with pytest.raises(ValueError):
        compare(data, 0)


def test_index_secondary_source_avoids_duplicate_fetch(monkeypatch, tmp_path):
    from quantit.data import indices
    frame = pd.DataFrame({k: np.arange(1.,11.) for k in ["open","high","low","close","volume"]},
                         index=pd.date_range("2026-01-01", periods=10))
    monkeypatch.setattr(indices,"INDEX_CACHE_DIR",tmp_path)
    calls = []
    def load(code):
        calls.append(code)
        return frame
    monkeypatch.setattr(indices,"_ak_sina_us_index",load)
    monkeypatch.setattr(indices,"_yahoo_history",lambda *args:pytest.fail("duplicate download"))
    for _ in range(2):
        value, _ = indices._fetch_symbol("^GSPC","2026-01-01","2026-01-10")
        assert len(value)==10
    assert calls==["^GSPC"]


@pytest.mark.parametrize("bad", ["0", "-0.5", "inf", "nan"])
def test_invalid_watch_thresholds_rejected(setup, bad):
    client, _, _ = setup
    url = "/api/v1/watchlist/signals"
    assert client.get(url, params={"market": "cn", "symbol": "000333.SZ", "entry": bad}).status_code == 422
    assert client.post(url, json={"items": [], "sell": bad}).status_code == 422


def test_cache_damage_and_precision(setup):
    client, _, _ = setup
    key = watch._cache_key("cn", "000333.SZ", .015, .05, "latest")
    assert key != watch._cache_key("cn", "000333.SZ", .0150001, .05, "latest")
    path = watch._cache_path(key)
    for broken in ["{", "null", '{"_cached_at":"bad","data":{}}', '{"data":{"asof":7}}']:
        path.write_text(broken)
        assert watch._read_cache(key) is None
        assert client.get("/api/v1/watchlist/snapshot").json()["items"] == []


def test_quarantine_existing_data_once(tmp_path):
    from quantit.data.daily_store import DailyStore, COLUMNS
    path = tmp_path/"daily.sqlite3"
    store = DailyStore(path)
    bars = pd.DataFrame({c:[1.,2.,3.] for c in COLUMNS}, index=pd.date_range("2025-05-01", periods=3))
    store.save("us","TEST","original","raw",bars)
    with store.connect() as db:
        db.execute("DROP TABLE daily_quarantine")
        db.execute("PRAGMA user_version=0")
        db.execute("UPDATE daily SET close=99 WHERE day='2025-05-03'")
    for _ in range(2):
        store = DailyStore(path)
        assert store.read("us","TEST").close.tolist() == [1.,2.]
        assert store.summary()[0]["latest"] == "2025-05-02"
        with store.connect() as db:
            assert db.execute("SELECT close FROM daily_quarantine").fetchall() == [(99.,)]


def test_reject_bad_and_truncated_prices(tmp_path):
    from quantit.data.daily_store import DailyStore, COLUMNS
    store = DailyStore(tmp_path/"daily.sqlite3")
    frame = pd.DataFrame({k: np.arange(1., 91.) for k in COLUMNS}, index=pd.bdate_range("2025-01-01", periods=90))
    frame.iloc[-1, frame.columns.get_loc("high")] = 2
    store.save("cn","TEST","one","raw",frame)
    store.save("cn","TEST","one","raw",frame.tail(1).assign(high=90))
    assert store.read("cn","TEST").close.tolist() == list(range(1,90))


def test_stored_chart_and_overlay_share_snapshot(setup, monkeypatch):
    from quantit.api.trendlines import _bars_frame
    client, frame, adapter = setup
    frame.attrs.update(source="test", basis="adjusted")
    adapter.provider = SimpleNamespace(store=SimpleNamespace(read=lambda *_:frame))
    def fail(*args):
        raise ValueError("offline")
    adapter.fetch_bars = fail
    data = client.get("/api/v1/desk/daily?market=cn&symbol=000333.SZ").json()
    saved = _bars_frame(adapter,"000333.SZ","1d","","")
    assert saved.attrs["saved"]
    assert data["bars"][-1]["time"] == str(saved.index[-1].date())
    assert data["bars"][-1]["close"] == saved.close.iloc[-1]
    with pytest.raises(ValueError):
        _bars_frame(adapter,"000333.SZ","1h","","")


def test_retry_progress_is_per_batch_and_recovers(setup,monkeypatch):
    import threading
    scanner = setup[0].app.state.scanner
    scanner.universe = [["cn","one"],["cn","two"]]
    calls = []
    done = threading.Event()
    def compute(_, market, symbol, *args, **kwargs):
        calls.append(symbol)
        if len(calls) == 1:
            raise ValueError("unavailable")
        done.set()
        return {}
    monkeypatch.setattr(watch,"compute_one",compute)
    for retry, count in [(False,2),(True,1)]:
        done.clear()
        scanner.start(retry)
        assert done.wait(3)
        for _ in range(100):
            if not scanner.running:
                break
            threading.Event().wait(.005)
        assert not scanner.running
        assert scanner.batch_size == scanner.done == count
    assert calls == ["one","two","one"] and not scanner.errors


def test_watch_methods_are_isolated_and_persisted(setup):
    client, frame, _ = setup
    root = "/api/v1/watchlist/"
    for method in ("poly", "ema"):
        row = watch.compute_one(client.app.state.scanner.registry, "cn", "000333.SZ",
                                .015, .05, method=method, refresh=True)
        assert row["rule_id"] == watch.METHODS[method][0]
        params = dict(market="cn", symbol="000333.SZ", method=method)
        chart = client.get(root+"chart", params=params).json()
        assert chart["series"][0]["label"] == watch.METHODS[method][1]
        assert client.get(root+"snapshot", params={"method":method}).json()["items"][0]["gap"] == row["gap"]
    assert client.get(root+"snapshot?method=wrong").status_code == 422
    assert client.get(root+"snapshot?method=sma").json()["items"] == []
    assert client.get(root+"chart?method=sma&market=cn&symbol=000333.SZ").json()["error"] == "指标不足"


def test_skip_only_unchanged_watch_rows(setup, monkeypatch):
    from quantit.data.daily_store import DailyStore
    client, frame, _ = setup
    store = DailyStore(watch.CACHE_DIR / "test.db")
    store.save("cn", "000333.SZ", "fixture", "adjusted", frame)
    scanner = watch.WatchScanner(client.app.state.scanner.registry, store=store)
    scanner.universe = [["cn","000333.SZ"]]
    monkeypatch.setattr("quantit.data.daily_store.cutoff", lambda v: frame.index[-1])
    stamp = watch.source_versions(store)[("cn","000333.SZ")][1]
    watch.compute_one(scanner.registry, "cn", "000333.SZ", .015, .05, stamp=stamp)
    scanner.start()
    assert scanner.skipped == 1 and scanner.batch_size == 0 and not scanner.running
    with store.connect() as db:
        db.execute("UPDATE coverage SET updated='corrected'")
    scanner.start()
    assert scanner.skipped == 0 and scanner.batch_size == 1
    import time
    for _ in range(100):
        if not scanner.running:
            break
        time.sleep(.01)
    assert not scanner.running and not scanner.errors


@pytest.mark.parametrize("method", [
    "pair_polyreg_40_2_savgol_20_3", "pair_polyreg_40_2_savgol_21_0",
    "pair_sma_1000_0_ema_30_0", "pair_sma_30_0_sma_30_0",
    "pair_polyreg_21_3_savgol_21_3", "pair_ema_8_1_sma_5_0",
])
def test_invalid_combinations_rejected(setup, method):
    client = setup[0]
    root = "/api/v1/watchlist/"
    assert client.get(root+"snapshot", params={"method": method}).status_code == 422
    assert client.post(root+"refresh", params={"method": method}).status_code == 422


def test_short_preset_and_custom_gap(setup):
    client, frame, _ = setup
    frame["close"] = 100 + 5*np.sin(np.arange(len(frame))*.3)
    root = "/api/v1/watchlist/"
    params = {"market":"cn", "symbol":"000333.SZ"}
    short = client.get(root+"chart", params=dict(params, method="short")).json()
    ref = watch.polynomial_regression(frame.close, 40, 2)
    sg = watch.savitzky_golay(frame.close, 21, 3, causal=True)
    assert short["gap"] == pytest.approx(((sg-ref)/frame.close).iloc[-1])
    assert [x["label"] for x in short["series"]] == ["多项式 40/阶2", "因果 SG 21/阶3"]
    for method in ("pair_ema_36_0_savgol_23_3", "pair_savgol_23_3_ema_36_0"):
        result = watch.compute_one(client.app.state.scanner.registry, "cn", "000333.SZ",
                                   .015, .05, method=method, refresh=True)
        expected = (watch.savitzky_golay(frame.close,23,3,causal=True)-watch.ema(frame.close,36))/frame.close
        assert result["gap"] == pytest.approx(expected.iloc[-1] * (1 if method.startswith("pair_ema") else -1))
        assert client.get(root+"snapshot", params={"method":method}).json()["items"][0]["rule_id"] == method


def test_blue_chips_have_dated_cap_and_sector(setup):
    client = setup[0]
    root = "/api/v1/watchlist/snapshot"
    data = client.get(root+"?blue=true").json()
    assert data["total"] == len(data["pool"]) == 51
    assert sum(x["market"] == "us" for x in data["pool"]) == 24
    assert sum(x["market"] == "hk" for x in data["pool"]) == 27
    assert all(x["cap"] >= 1000 and x["date"] and x["sector"] and x["name"] for x in data["pool"])
    assert client.get(root+"?blue=true&trend=true").status_code == 422
