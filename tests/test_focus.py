from datetime import datetime, timezone
import sqlite3

import numpy as np
import pandas as pd
import pytest

from quantit.research.factor_lab import weights
from quantit.research.focus import attribution, sector_match, metrics
from quantit.research.focus_ledger import FIRST, MODELS, record, settle
from scripts.build_focus import membership, decisions


def test_rank_independent_benchmark_with_suspension():
    score = pd.Series([float("nan")] + list(range(15)))
    old = pd.Series([0.1] + [0.06] * 15)
    a = weights(score, old, score.notna(), broad=True, all_tradable=True)
    b = weights(-score, old, score.notna(), broad=True, all_tradable=True)
    pd.testing.assert_series_equal(a, b)
    assert a[0] == 0.1 and a.min() > 0 and a.sum() == pytest.approx(1.0)


def test_sector_budget_and_active_contribution():
    group = pd.Series(["a", "a", "b"])
    base = pd.Series([0.25, 0.25, 0.5])
    w = sector_match(pd.Series([2.0, 1.0, 3.0]), base, group)
    assert w.tolist() == [0.5, 0, 0.5]
    y = pd.DataFrame([[0.2, 0, 0.05]])
    sectors, stocks = attribution(w.to_frame().T, base.to_frame().T, y, group)
    assert sum(s["contribution"] for s in sectors) == pytest.approx(0.05)
    assert sum(s["contribution"] for s in stocks) == pytest.approx(0.05)


def test_membership_never_fills_missing_months(tmp_path):
    x = pd.DataFrame(
        {"a": [1.0, 1.0, 1.0]}, index=pd.period_range("2024-01", periods=3, freq="M")
    )
    path = tmp_path / "index.csv"
    x.iloc[:2].to_csv(path)
    assert len(membership(path, x, x)) == 2
    x.iloc[[0, 2]].to_csv(path)
    with pytest.raises(ValueError, match="intermediate"):
        membership(path, x, x)


def test_trim_and_drawdown_include_first_month():
    perf = pd.DataFrame(
        {
            "net": [-0.2, 0, 0.3, 0.2, 0.1, 0],
            "stress": [-0.2] * 6,
            "turnover": [1.0] * 6,
        }
    )
    base = perf * 0
    m = metrics("a", "test", perf, base)
    assert m["drawdown"] == pytest.approx(-0.2)
    assert m["trimmed"] < 0 and m["lower"] <= m["upper"]


def test_frozen_decisions_and_prospective_settlement(tmp_path):
    db = tmp_path / "test.db"
    book = {"holdings": {"a": 1.0}, "baseline": {"a": 0.5, "b": 0.5}}
    cohort = dict.fromkeys(MODELS, book)
    now = datetime(2026, 12, 16, 0, tzinfo=timezone.utc)
    stamp = record(db, FIRST, cohort, now)
    assert record(db, FIRST, cohort, now) == stamp
    assert stamp[1] == "2026-12-17"
    with pytest.raises(ValueError, match="revised"):
        record(
            db, FIRST, {**cohort, "master_hk": {**book, "holdings": {"b": 1.0}}}, now
        )
    with pytest.raises(ValueError, match="future"):
        record(db, FIRST + 1, cohort, now)
    record(db, FIRST + 1, cohort, datetime(2027, 1, 4, tzinfo=timezone.utc))
    prices = pd.DataFrame(
        {"a": [100.0, 110.0], "b": [80.0, 80.0]},
        index=pd.to_datetime(["2026-12-17", "2027-01-05"]),
    )
    with pytest.raises(ValueError):
        settle(db, FIRST, "master_hk", prices, "2027-01-04")
    with pytest.raises(ValueError):
        settle(db, FIRST, "master_hk", prices.assign(b=np.nan), "2027-01-05")
    result = settle(db, FIRST, "master_hk", prices, "2027-01-05")
    assert result["holdings"] == pytest.approx(1.1 * (1 - 0.0025) ** 2 - 1)
    with pytest.raises(sqlite3.IntegrityError):
        settle(db, FIRST, "master_hk", prices, "2027-01-05")


def test_stale_decision_not_filled():
    frame = pd.DataFrame([range(20)], index=[FIRST])
    with pytest.raises(ValueError, match="Missing signal"):
        decisions(frame, frame.notna(), FIRST + 1, {})


def test_cash_claim_release():
    from scripts.expand_focus_hk import cash_event

    dates = pd.period_range("2026-01", periods=3, freq="M")
    y = pd.DataFrame({"0011.HK": [0.02, np.nan, np.nan]}, index=dates)
    flags = y.notna()
    cash_event(y, flags, 154.0)
    assert y.iloc[0, 0] == pytest.approx(155 / 154 - 1)
    assert y.iloc[1, 0] == 0 and flags.iloc[:, 0].tolist() == [True, False, True]
    with pytest.raises(ValueError):
        cash_event(y, flags, 100.0)
