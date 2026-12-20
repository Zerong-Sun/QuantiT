"""Value strategy economics, point-in-time boundaries and execution invariants."""
from pathlib import Path
import numpy as np
import pandas as pd
import pytest

from quantit.data.cn_quality import financial_events, build_panel
from quantit.research.universes import CN_QUALITY
from quantit.strategy.cn_book import CNQualityBookStrategy


def panel(symbol="000333.SZ", n=60, discount=.40):
    days = pd.bdate_range("2025-01-01", periods=n)
    return pd.DataFrame({"open": 60., "high": 61., "low": 59., "close": 60., "signal_close": 60.,
        "volume": 1e7, "quality_ok": True, "quality_reason": "pass", "financial_fresh": True,
        "discount": discount, "upside": .6, "volatility": .25, "valuation_spread": .5,
        "stable": True, "hot": False, "liquid": True, "price_valid": True}, index=days)


def annual_rows():
    return [{"REPORT_DATE": f"{y}-12-31", "NOTICE_DATE": f"{y+1}-03-01", "UPDATE_DATE": f"{y+1}-03-01",
        "EPSJB": 2., "EPSKCJB": 1.8, "BPS": 10., "ROEJQ": 18., "MGJYXJJE": 3., "ZCFZL": 40.,
        "KCFJCXSYJLRTZ": 5., "TOTALOPERATEREVETZ": 5.} for y in range(2015, 2020)]


def test_quality_pool_is_candidates_and_no_etf():
    assert len(CN_QUALITY) == 24
    assert "601398.SS" in CN_QUALITY and "510300.SS" not in CN_QUALITY
    assert "603000.SS" not in CN_QUALITY


def test_financial_publication_and_revision_lag():
    rows = annual_rows()
    rows[-1]["UPDATE_DATE"] = "2020-04-10"
    e = financial_events(rows, "industrial")
    assert not e.loc[:"2020-04-10"].quality_ok.any()
    assert e.loc["2020-04-11", "quality_ok"]
    assert e.loc["2020-04-11", "annual_years"] == 5


def test_missing_cashflow_and_bank_metrics_fail_closed():
    rows = annual_rows()
    rows[-1]["MGJYXJJE"] = None
    assert not financial_events(rows, "industrial").iloc[-1].quality_ok
    assert not financial_events(annual_rows(), "bank").iloc[-1].quality_ok


def test_bank_uses_asset_quality_not_industrial_debt():
    rows = annual_rows()
    for r in rows:
        r.update(ZCFZL=94, MGJYXJJE=-1, NONPERLOAN=1.3, BLDKBBL=210, HXYJBCZL=13)
    assert financial_events(rows, "bank").iloc[-1].quality_ok


def test_panel_future_financial_changes_do_not_change_past():
    prices = panel(n=750).drop(columns=["quality_ok", "quality_reason", "financial_fresh", "discount", "upside", "volatility", "valuation_spread", "stable", "hot", "liquid", "price_valid"])
    e = financial_events(annual_rows(), "industrial")
    first = build_panel(prices, e, "industrial")
    future = e.iloc[-1:].copy()
    future.index = pd.DatetimeIndex(["2030-01-01"], name="available")
    future["eps_ttm"] = 1000
    second = build_panel(prices, pd.concat([e, future]), "industrial")
    pd.testing.assert_frame_equal(first, second)


def test_entries_are_weekly_and_limited_to_three_tranches():
    f = panel(); s = CNQualityBookStrategy(universe=("000333.SZ",))
    held, state = {}, {}
    levels = []
    for d in f.index[:21]:
        held, state, diag = s.evaluate({"000333.SZ": f}, d, held, state)
        levels.append(held.get("000333.SZ", 0))
    assert levels[0] == pytest.approx(.10/3)
    assert levels[4] == pytest.approx(.10/3)
    assert levels[5] == pytest.approx(.20/3)
    assert max(levels) == pytest.approx(.1)


def test_direct_vs_stabilization():
    f = panel(); f["stable"] = False
    direct = CNQualityBookStrategy(entry_mode="direct")
    stabilized = CNQualityBookStrategy()
    assert direct.evaluate({"000333.SZ": f}, f.index[-1], {})[0]["000333.SZ"] > 0
    assert stabilized.evaluate({"000333.SZ": f}, f.index[-1], {})[0] == {}


@pytest.mark.parametrize("field,value", [("quality_ok", False), ("financial_fresh", False), ("hot", True),
    ("volatility", .05), ("valuation_spread", .05), ("price_valid", False)])
def test_no_new_risk_when_gate_fails(field, value):
    f = panel(); f[field] = value
    assert CNQualityBookStrategy().evaluate({"000333.SZ": f}, f.index[-1], {})[0] == {}


def test_quality_failure_exits_but_missing_finance_does_not_fake_failure():
    f = panel(); f["quality_ok"] = False
    s = CNQualityBookStrategy()
    target, _, _ = s.evaluate({"000333.SZ": f}, f.index[-1], {"000333.SZ": .08})
    assert target["000333.SZ"] == 0
    f["financial_fresh"] = False
    assert s.evaluate({"000333.SZ": f}, f.index[-1], {"000333.SZ": .08})[0]["000333.SZ"] == .08


def test_staged_profit_taking_no_rebuy_during_exit():
    f = panel(); s = CNQualityBookStrategy()
    held, state = {"000333.SZ": .10}, {}
    f["discount"] = .07
    held, state, _ = s.evaluate({"000333.SZ": f}, f.index[10], held, state)
    assert held["000333.SZ"] == pytest.approx(.2/3)
    f["discount"] = -.01
    held, state, _ = s.evaluate({"000333.SZ": f}, f.index[11], held, state)
    assert held["000333.SZ"] == pytest.approx(.1/3)
    f["discount"] = .40
    held, state, _ = s.evaluate({"000333.SZ": f}, f.index[20], held, state)
    assert held["000333.SZ"] == pytest.approx(.1/3)
    f["discount"] = -.11
    assert s.evaluate({"000333.SZ": f}, f.index[21], held, state)[0]["000333.SZ"] == 0


def test_rejected_exit_is_retried_until_actual_flat():
    f = panel(); f["quality_ok"] = False
    s = CNQualityBookStrategy()
    _, state, _ = s.evaluate({"000333.SZ": f}, f.index[10], {"000333.SZ": .08})
    f["quality_ok"] = True
    assert s.evaluate({"000333.SZ": f}, f.index[11], {"000333.SZ": .08}, state)[0]["000333.SZ"] == 0


def test_sector_and_gross_caps_dont_redistribute():
    names = ("000333.SZ", "000651.SZ", "600690.SS", "002032.SZ")
    frames = {s: panel() for s in names}
    target, _, _ = CNQualityBookStrategy().evaluate(frames, frames[names[0]].index[-1], {s: .10 for s in names})
    assert sum(target.values()) <= .25 + 1e-9
    assert all(w <= .1 for w in target.values())


def test_catalog_replaces_momentum_parameters():
    from quantit.strategy.catalog import get_strategy
    row = get_strategy("cn_quality_book")
    names = {p["name"] for p in row["parameters"]}
    assert {"entry_discount", "max_sector_weight", "stop_loss"} <= names
    assert "risk_off_scale" not in names
    assert "估值修复" in row["name"]


def test_legacy_configuration_cannot_change_new_risk_model():
    from quantit.strategy.cn_book import config_params
    assert config_params({"risk_off_scale": .9, "lookback": 252, "entry_discount": .25}) == {"entry_discount": .25}


def test_replay_next_open_board_lots_and_costs():
    from quantit.research.cn_quality import replay
    f = panel(n=25)
    f["dividends"], f["stock_splits"] = 0., 1.
    f.loc[f.index[1], "open"] = 61.
    result = replay({"000333.SZ": f}, str(f.index[0].date()), str(f.index[-1].date()))
    first = result["trades"][0]
    assert first["signal_day"] == str(f.index[0].date())
    assert first["date"] == str(f.index[1].date())
    assert first["price"] == pytest.approx(61 * 1.0005)
    assert first["quantity"] % 100 == 0
    assert first["fee"] == pytest.approx(max(5., first["notional"] * .0003))
    assert result["curve"].cash.min() >= 0


def test_replay_blocks_buy_at_upper_limit():
    from quantit.research.cn_quality import replay
    f = panel(n=6)
    # first day supplies the reference; first signal queues a buy for the next open.
    f.loc[f.index[1], "open"] = 66.
    r = replay({"000333.SZ": f}, str(f.index[0].date()), str(f.index[-1].date()))
    assert r["rejects"]
    assert not any(t["date"] == str(f.index[1].date()) for t in r["trades"])


def test_no_rebalancing_a_hold_at_next_open_gap():
    from quantit.research.cn_quality import replay
    f = panel(n=6)
    f.loc[f.index[2], "open"] = 56.
    r = replay({"000333.SZ": f}, str(f.index[0].date()), str(f.index[-1].date()), variant="buy_hold")
    assert len(r["trades"]) == 1


def test_api_exposes_candidate_vs_eligible_without_market_data():
    from quantit.api.cn_quality import snapshot
    result = snapshot()
    assert result["candidate_count"] == 24
    assert result["qualified_count"] == 0
    assert all(r["action"] == "blocked" for r in result["rows"])


def test_monthly_provider_response_cannot_pass_as_daily():
    from quantit.data.cn_quality import yahoo_prices
    with pytest.raises(ValueError, match="non-daily"):
        yahoo_prices({"chart": {"result": [{"meta": {"dataGranularity": "1mo"}}]}})


def test_removed_legacy_holding_exits_even_without_new_financial_panel():
    strategy = CNQualityBookStrategy()
    targets, state, decisions = strategy.evaluate({}, '2026-10-23', {'601318.SS': .05})
    assert targets['601318.SS'] == 0
    assert decisions['601318.SS']['action'] == 'exit'
    assert state['names']['601318.SS']['exit_requested']
