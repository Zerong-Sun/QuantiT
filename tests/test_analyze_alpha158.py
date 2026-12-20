import numpy as np
import pandas as pd
import pytest

from scripts.analyze_alpha158 import monthly, summarize


def test_monthly_unlags_stored_features_and_excludes_incomplete_returns():
    dates = pd.to_datetime(["2024-01-31", "2024-02-01", "2024-02-29", "2024-03-01", "2024-03-04"])
    prices = pd.DataFrame({"A": [20, 10, 30, 12, 50], "B": [9, 4, 7, 8, 14]}, index=dates)
    volume = prices.copy()
    volume.loc[dates[3], "B"] = 0
    panel = pd.concat({"open": prices, "volume": volume}, axis=1)
    features = pd.DataFrame(
        {"ROC5": range(10)},
        index=pd.MultiIndex.from_product([dates, ["A", "B"]], names=["date", "instrument"]),
    )
    selected, returns = monthly(panel, features)
    assert selected.loc[(dates[0], "A"), "ROC5"] == 2
    assert list(returns.index) == [dates[0], dates[2]]
    assert returns.iloc[0, 0] == pytest.approx(0.2)
    assert returns.B.isna().all()
    assert returns.iloc[1].isna().all()


def test_monthly_ic_requires_twelve_months_and_uses_raw_direction():
    dates = pd.date_range("2020-01-01", periods=13, freq="MS")
    labels = pd.DataFrame(np.tile(np.arange(15), (13, 1)), index=dates)
    features = -labels.rename_axis(index="date", columns="instrument").stack().to_frame("ROC5")
    labels.iloc[-1] = np.nan
    factor, sample = summarize("ROC5", "test", features, labels)
    assert factor["markets"][0]["ic"] == -1
    assert sample.index[0][0] == dates[-2]
    labels.iloc[0, 0] = np.nan
    factor, _ = summarize("ROC5", "test", features, labels)
    assert factor["markets"][0]["ic"] is None
