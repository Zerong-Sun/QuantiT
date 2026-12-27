"""Black-Scholes values, put-call parity, IV round-trip, and warrant scaling."""

from math import exp, isclose

import pytest

from quantit.research.derivatives import black_scholes, implied_volatility, warrant_analytics
from quantit.research.warrant_diagnostics import annotate_candidate, filter_candidates


def test_atm_call_matches_known_black_scholes_value():
    greeks = black_scholes(100, 100, 365, 0.2, rate=0.05, dividend=0.0, side="call")
    assert greeks.price == pytest.approx(10.4506, rel=1e-4)
    assert 0.5 < greeks.delta < 0.7
    assert greeks.gamma > 0
    assert greeks.vega > 0
    assert greeks.theta < 0


def test_put_call_parity():
    spot, strike, dte, vol, rate, dividend = 100.0, 95.0, 180.0, 0.25, 0.03, 0.01
    call = black_scholes(spot, strike, dte, vol, rate, dividend, "call")
    put = black_scholes(spot, strike, dte, vol, rate, dividend, "put")
    t = dte / 365.0
    lhs = call.price - put.price
    rhs = spot * exp(-dividend * t) - strike * exp(-rate * t)
    assert lhs == pytest.approx(rhs, rel=1e-9, abs=1e-9)


def test_iv_round_trip_and_expiry_boundary():
    price = black_scholes(50, 52, 90, 0.35, 0.02, 0.0, "put").price
    solved = implied_volatility(price, 50, 52, 90, 0.02, 0.0, "put")
    assert solved == pytest.approx(0.35, rel=1e-4, abs=1e-4)
    expired = black_scholes(110, 100, 0, 0.2, side="call")
    assert expired.price == pytest.approx(10.0)
    assert expired.delta == 1.0
    with pytest.raises(ValueError):
        black_scholes(100, 100, -1, 0.2)


def test_warrant_conversion_ratio_scales_package_and_gearing():
    option = black_scholes(100, 100, 120, 0.3, side="call")
    warrant = warrant_analytics(100, 100, 120, option.price / 10.0, conversion_ratio=10.0, vol=0.3, side="call")
    assert warrant.package_price == pytest.approx(option.price)
    assert warrant.iv == pytest.approx(0.3)
    assert warrant.effective_gearing == pytest.approx(abs(option.delta) * 100 / option.price)
    solved = warrant_analytics(100, 100, 120, option.price / 10.0, conversion_ratio=10.0, side="call")
    assert solved.iv == pytest.approx(0.3, rel=1e-4)


def test_observational_annotation_does_not_filter_by_default():
    row = {"code": "13005", "side": 1, "close": 0.25, "strike": 100.0, "dte": 120, "ratio": 10.0}
    annotated = annotate_candidate(row, spot=100.0)
    assert annotated["iv_diagnostic"] is not None
    assert annotated["theta_diagnostic"] is not None
    assert filter_candidates([annotated], max_iv=0.01, enabled=False) == [annotated]
    expensive = dict(annotated, iv_diagnostic=0.9)
    assert filter_candidates([expensive], max_iv=0.5, enabled=True) == []
    missing = annotate_candidate({"code": "x"}, spot=100.0)
    assert missing["greeks_error"]


def test_zero_vol_and_deep_itm_put():
    put = black_scholes(80, 100, 30, 0.0, side="put")
    assert put.price == pytest.approx(20.0)
    assert put.delta == -1.0
    assert isclose(black_scholes(100, 100, 10, 0.2, side="call").gamma, black_scholes(100, 100, 10, 0.2, side="put").gamma)
