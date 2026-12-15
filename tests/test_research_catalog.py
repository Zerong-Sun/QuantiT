import gzip
import json

import pandas as pd
import pytest
from starlette.requests import Request

from quantit.api import factor_lab as api
from scripts.build_research_catalog import daily, market, strategy


def request(**headers):
    return Request(
        {
            "type": "http",
            "headers": [(k.encode(), v.encode()) for k, v in headers.items()],
        }
    )


def test_partial_refresh_and_compression(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "ROOT", tmp_path)
    (tmp_path / "fundamental.json").write_text("{")
    file = tmp_path / "catalog.json"
    file.write_text(json.dumps({"notes": ["first"]}))
    first = api.factor_lab(request(**{"accept-encoding": "gzip"}))
    data = json.loads(gzip.decompress(first.body))
    assert "first" in data["notes"]
    assert any("fundamental" in item for item in data["notes"])
    conditional = request(**{"if-none-match": first.headers["etag"]})
    assert api.factor_lab(conditional).status_code == 304
    file.write_text(json.dumps({"notes": ["updated"]}))
    assert "updated" in json.loads(api.factor_lab(conditional).body)["notes"]


def test_percent_units_and_missing_dates():
    x = pd.Series([0.01, None, -0.03], index=["2020-01", "2020-02", "2020-03"])
    item = market("us", x * 100)
    assert item["n"] == 2 and item["series"][-1]["value"] == -3
    assert item["asof"] == "2020-03"


def test_daily_compounding_and_alignment(tmp_path):
    path = tmp_path / "daily.csv"
    path.write_text("date,net_return,turnover\n2020-01-02,.1,.5\n2020-01-03,-.1,.25\n")
    df = daily(path)
    assert df.iloc[0].net == pytest.approx(-0.01)
    assert df.iloc[0].turnover == 0.75
    assert (
        strategy("test", "name", "us", "source", "desc", df, df)["series"][0]["stress"]
        is None
    )
    with pytest.raises(ValueError):
        strategy("test", "name", "us", "source", "desc", df, df.iloc[:0])


def test_quality_excludes_unannounced_and_incomplete_statements():
    from scripts.build_research_catalog import quality_scores

    y = pd.DataFrame(
        0.0, index=pd.period_range("2024-04", periods=2, freq="M"), columns=["a", "b"]
    )
    a = pd.DataFrame(
        dict(
            period=[pd.Timestamp("2023-12-31")],
            available=[pd.Timestamp("2024-04-01")],
            roe=[12],
            roa=[4],
            debt=[50],
        )
    )
    raw = {"a": a, "b": a.assign(debt=float("nan"))}
    scores = quality_scores(raw, y, y.notna())
    assert scores.iloc[0].isna().all()
    assert pd.notna(scores.iloc[1, 0]) and pd.isna(scores.iloc[1, 1])


def test_sparse_month_preserves_drift_without_trade():
    from quantit.research.factor_lab import simulate

    dates = pd.period_range("2024-01", periods=3, freq="M")
    scores = pd.DataFrame([range(15)] * 3, index=dates, dtype=float)
    scores.iloc[1] = float("nan")
    y = scores.fillna(0) * 0
    y.iloc[0, 14] = 0.25
    with pytest.raises(ValueError, match="insufficient"):
        simulate(scores, y, y.notna(), 0.002)
    returns, weights = simulate(scores, y, y.notna(), 0.002, hold_if_sparse=True)
    assert returns.turnover.iloc[1] == 0
    assert weights.iloc[1, 14] == pytest.approx(0.25 / 1.05)
