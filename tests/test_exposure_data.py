"""Fourth-round inventory, calendar, acquisition and price-history checks."""
import gzip
from hashlib import sha256

import numpy as np
import pandas as pd
import pytest

from quantit.research.strategy_lab import exposure_data as data


def _sample():
    # Tiny sessions with a one-stock portfolio in each independently funded period.
    sessions = pd.to_datetime(["2019-12-31", "2020-01-02", "2020-01-03", "2020-02-03",
                               "2023-12-29", "2024-01-02", "2024-01-03", "2024-02-01"])
    ledger, marks = [], []
    for stage, i in zip(data.STAGES, (0, 4)):
        ledger.append(dict(stage=stage, date=sessions[i], entry=sessions[i+1], exit=sessions[i+3],
                           names=1, gross=.1, turnover=2., net=1.1*.999**2-1))
        for date, value in zip(sessions[i+1:i+4], [.999, .9*.999, 1.1*.999**2]):
            marks.append(dict(stage=stage, date=date, peers=value))
    ledger = pd.DataFrame(ledger)
    weights = ledger[["stage", *data.DATES]].assign(symbol="A", weight=1.)
    opens = pd.DataFrame({"A": [np.nan, 100., 95., 110.]*2}, index=sessions)
    closes = pd.DataFrame({"A": [np.nan, 100., 90., np.nan]*2}, index=sessions)
    amount = pd.DataFrame(1., index=sessions, columns=["A"])
    return weights, ledger, pd.DataFrame(marks), opens, closes, amount, []


def test_zero_volume_flagged_only_on_intermediate_dates():
    sample = _sample()
    amount = sample[5]
    amount.iloc[2, 0] = 0.
    summary, flags = data._reconcile(*sample)
    assert flags == [{"stage": "validation", "symbol": "A", "date": "2020-01-03"}]
    for stage in data.STAGES:
        assert summary[stage]["max_nav_error"] < 1e-14
        assert summary[stage]["open_marks"] == 3 and summary[stage]["close_marks"] == 2
    amount.iloc[3, 0] = 0.
    with pytest.raises(ValueError, match="volume"):
        data._reconcile(*sample)


def test_signal_and_daily_calendar_must_match():
    sample = _sample()
    ledger = sample[1]
    with pytest.raises(ValueError, match="daily valuation"):
        data._reconcile(*sample[:2], sample[2].drop(1), *sample[3:])
    ledger.loc[0, "date"] = ledger.loc[0, "entry"]
    with pytest.raises(ValueError, match="month-end"):
        data._reconcile(*sample)


def test_invalid_intramonth_prices_daily_nav_and_monthly_returns_rejected():
    for idx in [3, 4]:
        sample = _sample()
        sample[idx].iloc[2, 0] = np.nan
        with pytest.raises(ValueError, match="Unpriced"):
            data._reconcile(*sample)
    for index, column in [(1, "turnover"), (1, "gross"), (1, "net"), (2, "peers")]:
        sample = _sample()
        sample[index].loc[0, column] += .001
        with pytest.raises(AssertionError):
            data._reconcile(*sample)


def test_cash_acquisition_only_until_exit_and_no_reentry():
    sessions = pd.to_datetime(["2021-04-01", "2021-04-14", "2021-04-15", "2021-05-03", "2021-05-04"])
    opened = pd.DataFrame({"VAR": [2., 3., np.nan, np.nan, np.nan]}, index=sessions)
    closes = opened.copy()
    held = pd.DataFrame([dict(stage="validation", symbol="VAR", entry=sessions[0], exit=sessions[3])])
    events = data._cash_marks(held, opened, closes, {"VAR": 4.})
    assert events == [dict(stage="validation", symbol="VAR", effective="2021-04-15",
                           exit="2021-05-03", cash_mark=4.)]
    for frame in (opened, closes):
        np.testing.assert_allclose(frame.VAR, [2., 3., 4., 4., np.nan])
    held.loc[0, "entry"] = sessions[2]
    with pytest.raises(ValueError, match="acquired"):
        data._cash_marks(held, opened, closes, {"VAR": 4.})


def test_cache_requires_both_raw_and_parsed_content_integrity(tmp_path, monkeypatch):
    sessions = pd.date_range("2020-01-01", periods=2)
    expected = pd.Series({"A": sha256(b"source").hexdigest()})
    bars = pd.DataFrame({("A", "open"): [1., 2.]}, index=sessions)
    manifest = pd.DataFrame(dict(symbol=["A"], sha256=[expected["A"]]))
    raw = tmp_path / "us-bars/A.json.gz"
    raw.parent.mkdir()
    raw.write_bytes(gzip.compress(b"source"))
    monkeypatch.setattr(data.equity_data, "_read_bars", lambda *_: (bars, {}, manifest))
    pd.testing.assert_frame_equal(data._yahoo(tmp_path, expected, sessions), bars)
    monkeypatch.setattr(data.equity_data, "_read_bars", lambda *_: pytest.fail("Cache missed"))
    pd.testing.assert_frame_equal(data._yahoo(tmp_path, expected, sessions), bars, check_freq=False)
    raw.write_bytes(gzip.compress(b"later"))
    with pytest.raises(ValueError, match="daily archive"):
        data._yahoo(tmp_path, expected, sessions)
    next((tmp_path / "round4/prices").glob("*.parquet")).write_bytes(b"bad cache")
    with pytest.raises(ValueError, match="frozen"):
        data._yahoo(tmp_path, expected, sessions)


def test_changed_reproduction_manifest_fails_before_any_write(tmp_path):
    directory = tmp_path / "round3/equity"
    directory.mkdir(parents=True)
    (directory / "reproduced.json").write_text("{}")
    with pytest.raises(ValueError, match="reproduced.json"):
        data._frozen(tmp_path)
    assert not (tmp_path / "round4").exists()
