import pandas as pd
import pytest

from quantit.research.vx_spread import _replay


def test_delayed_execution_roll_and_sign_reversal():
    days = ["2024-01-10", "2024-01-11", "2024-02-07", "2024-02-08", "2024-02-09"]
    a, b, c = "2024-02-14", "2024-03-20", "2024-04-17"
    curve = pd.DataFrame({
        "date": days, "roll": [True, False, True, False, False],
        "contract": [a, a, b, b, b], "second_contract": [b, b, c, c, c],
    })
    marks = [[10, 15, 30], [20, 15, 30], [19, 17, 20], [18, 16, 15], [16, 15, 16]]
    prices = {(day, m): px for day, row in zip(days, marks) for m, px in zip([a, b, c], row)}
    out = _replay(curve, prices, "卖近买次 · 正价差")
    # Old pair gains 3 points, new pair gains 2. Both switch signs in b.
    assert out["fees"] == 8 * 53
    assert out["entries"] == 2
    assert out["net"] == pytest.approx((5000 - 8 * 53) / 100_000)
    prices[days[0], b] = 9
    out = _replay(curve, prices, "卖近买次 · 正价差")
    assert out["net"] == pytest.approx((2000 - 4 * 53) / 100_000)
