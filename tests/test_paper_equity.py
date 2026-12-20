"""Local fixtures for the forward US equities adapter. No market downloads."""
from datetime import date
import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
import requests

from quantit.research.strategy_lab import paper_equity as pe


def _chart():
    times = [int(pd.Timestamp(f"{d} 09:30", tz=pe.NY).timestamp())
             for d in ["2024-06-07", "2024-06-10", "2024-06-11"]]
    meta = dict(symbol="BRK-B", currency="USD", instrumentType="EQUITY",
                exchangeTimezoneName=pe.NY.key, dataGranularity="1d",
                regularMarketTime=times[-1] + 23400)
    events = dict(splits={"a": dict(date=times[1], numerator=10, denominator=1)},
                  dividends={"b": dict(date=times[0], amount=.2)})
    quote = dict(open=[101, 102, 103], close=[100, 101, 102], high=[103]*3,
                 low=[99]*3, volume=[123456]*3)
    return dict(meta=meta, timestamp=times, events=events, indicators=dict(quote=[quote]))


def _blob(chart):
    return json.dumps(dict(chart=dict(result=[chart], error=None))).encode()


def test_same_day_split_and_later_share_unit_changes():
    raw = _blob(_chart())
    assert pe._execution_bar(raw, "BRK.B", date(2024, 6, 7)) == dict(
        open=1010., close=1000., dividend=2., split=1.)
    assert pe._execution_bar(raw, "BRK.B", date(2024, 6, 10)) == dict(
        open=102., close=101., dividend=0., split=10.)
    with pytest.raises(ValueError):
        pe._execution_bar(raw, "OTHER", date(2024, 6, 7))
    with pytest.raises(ValueError):
        pe._execution_bar(raw, "BRK.B", date(2024, 6, 6))


@pytest.mark.parametrize("bad", ["currency", "high", "volume", "split", "date", "cash", "close"])
def test_refuses_corrupt_or_incomplete_market_data(bad):
    item = _chart()
    if bad == "currency":
        item["meta"]["currency"] = "CAD"
    if bad == "date":
        item["timestamp"][0] = item["timestamp"][1]
    if bad == "cash":
        item["events"]["dividends"]["b"]["amount"] = -1
    if bad == "split":
        item["events"]["splits"]["a"]["denominator"] = 0
    if bad in ("high", "volume", "close"):
        item["indicators"]["quote"][0][bad][0] = {"high": 99, "volume": 0, "close": np.nan}[bad]
    with pytest.raises(ValueError):
        pe._execution_bar(_blob(item), "BRK.B", date(2024, 6, 7))


def test_cache_reused_across_books_and_invalid_responses_never_saved(monkeypatch, tmp_path):
    pytest.importorskip("exchange_calendars")
    calls = []

    def get(url, **kwargs):
        calls.append(url)
        return SimpleNamespace(content=_blob(_chart()), raise_for_status=lambda: None)

    monkeypatch.setattr(pe.requests, "get", get)
    monkeypatch.setattr(pe.time, "sleep", lambda t: None)
    one = pe.bars("2024-06-07", ["BRK.B"]*2, tmp_path)
    assert one == pe.bars("2024-06-07", ["BRK.B"], tmp_path)
    assert calls == [pe.YAHOO + "BRK-B"]
    with pytest.raises(ValueError):
        pe.bars("2024-06-07", ["ABC"], tmp_path)
    assert len(list((tmp_path / "forward").rglob("*.gz"))) == 1
    with pytest.raises(ValueError):
        pe.bars("2024-06-08", ["BRK.B"], tmp_path)
    with pytest.raises(ValueError):
        pe.bars("2024-06-07", ["../A"], tmp_path)
    with pytest.raises(ValueError):
        pe.targets("2024-06-07", "v", tmp_path)


def test_macro_failure_only_uses_treasury_for_fred_and_records_both_urls(monkeypatch, tmp_path):
    day = date(2025, 1, 31)
    urls = []
    builds = []

    def get(url):
        urls.append(url)
        year = 2024 if "2024" in url else 2025
        dates = pd.bdate_range(f"{year}-01-01", f"{year}-12-31")
        return pd.DataFrame({"Date": dates.strftime("%m/%d/%Y"),
                             "2 Yr": 3., "10 Yr": 4.}).to_csv(index=False).encode()

    def build(folder, refresh):
        builds.append(refresh)
        if refresh:
            raise requests.HTTPError(request=SimpleNamespace(url=pe.macro.SOURCES["DGS10"]))

    monkeypatch.setattr(pe, "get_bytes", get)
    monkeypatch.setattr(pe.macro, "build", build)
    pe._refresh(tmp_path, day)
    assert builds == [True, False]
    assert urls == [pe.TREASURY.format(year=year) for year in (2024, 2025)]
    for key, val in (("DGS2", 3.), ("DGS10", 4.)):
        path = tmp_path / "raw" / f"{key}.csv"
        assert pe.macro.parse(key, path.read_bytes())[key].eq(val).all()
        assert path.with_suffix(".url").read_text().splitlines() == urls
    monkeypatch.setattr(pe.macro, "build", lambda *a, **k: (_ for _ in ()).throw(
        requests.HTTPError(request=SimpleNamespace(url=pe.macro.SOURCES["vix"]))))
    with pytest.raises(requests.HTTPError):
        pe._refresh(tmp_path, day)


def test_rebuild_ignores_post_decision_prices_and_rejects_incomplete_pool():
    xc = pytest.importorskip("exchange_calendars")
    grid = xc.get_calendar("XNYS").sessions_in_range("2021-01-01", "2024-02-28").tz_localize(None)
    rng = np.random.default_rng(82)
    x = pd.Series(100 * np.cumprod(1 + rng.normal(0, .01, len(grid))), index=grid)
    bars = {"A": pd.DataFrame(dict(close=x, open=x*1.001, amount=1e7))}
    months = grid.to_period("M").unique()
    ff = pd.DataFrame(rng.normal(0, .03, (len(months), 7)), index=months,
                      columns=[*pe.equity_data.FF, "RF"])
    day = date(2024, 1, 31)
    features = pe._cross_section(bars, ff, day)
    bars["A"].loc["2024-02":] *= 3
    ff.loc["2023-11":] = -1.
    pd.testing.assert_frame_equal(features, pe._cross_section(bars, ff, day))
    bars["A"].loc["2024-01-31", "amount"] = 0
    with pytest.raises(ValueError, match="Incomplete monthly stock"):
        pe._cross_section(bars, ff, day)


def test_targets_rebuild_all_frozen_books(monkeypatch, tmp_path):
    pytest.importorskip("exchange_calendars")
    n = pe.UNIVERSE
    frame = pd.DataFrame(dict(date=pd.Timestamp("2024-01-31"),
                              symbol=[f"STK{i:03d}" for i in range(n)]))
    frame[pe.equity_data.FEATURES] = np.random.default_rng(85).normal(
        size=(n, len(pe.equity_data.FEATURES)))
    def inputs(root, dt, *, model_root):
        assert root == tmp_path.resolve()
        assert model_root == tmp_path / "pinned"
        return frame, tmp_path

    monkeypatch.setattr(pe, "_inputs", inputs)
    monkeypatch.setattr(pe.macro, "features", lambda dates, root: pd.DataFrame(
        0., index=dates, columns=pe.macro.LABELS).assign(vix=30.))
    tree = [[-1], [-1], [-2], [-2.], [0.]]
    model = dict(inputs=pe.equity_v2.INPUTS, extra=[tree], boost=[tree], rate=.05, intercept=0.)
    def load(day, root, version):
        assert root == tmp_path / "pinned" and version == "v"
        return model, "blend"

    monkeypatch.setattr(pe.equity_v2, "load_frozen", load)
    w = pe.targets("2024-01-31", "v", tmp_path, model_root=tmp_path / "pinned")
    assert set(w) == {"blend", "momentum", "defensive"}
    assert all(len(row) == 99 and set(row.values()) == {1/99} for row in w.values())
    assert set(w["momentum"]) == set(frame.nlargest(99, "mom12").symbol)
    assert w["defensive"] != w["blend"]
