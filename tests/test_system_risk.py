"""Offline coverage for the separate warning/recovery models and the event clock."""
from __future__ import annotations

import json
import sqlite3

from fastapi import FastAPI
from fastapi.testclient import TestClient
import numpy as np
import pandas as pd
import pytest

from quantit.api import frontend, strategy_lab
from quantit.research.strategy_lab import system_budget as budget, system_events as events
from quantit.research.strategy_lab import system_risk as study, system_signals as sig


def test_forward_loss_and_recovery_use_next_open_and_no_labels_past_end():
    dates = pd.bdate_range("2018-01-01", periods=26)
    df = pd.DataFrame({"SPY": 101., "open": 100.}, index=dates)
    df.iloc[0, 0] = 75.
    df.iloc[10, 0] = 95.9
    y = sig.outcomes(df)
    assert y.alarm.iloc[0] == 1 and y.rebound.iloc[0] == 1
    assert y.alarmEnd.iloc[0] == dates[10] and y.reboundEnd.iloc[0] == dates[20]
    df.iloc[11, 0] = 90.
    df.iloc[10, 0] = 101.
    y = sig.outcomes(df)
    assert y.alarm.iloc[0] == 0 and y.rebound.iloc[0] == 0
    assert y.rebound.tail(20).isna().all() and y.alarm.tail(10).isna().all()


def test_purge_and_pressure_training_have_no_access_to_future_rows(monkeypatch):
    monkeypatch.setitem(sig.PARAMS, "n_estimators", 4)
    dates = pd.bdate_range("2018-01-01", "2020-03-01")
    f = pd.DataFrame(dict(a=np.arange(len(dates))%9), index=dates)
    label = f.a.mod(2)
    end = dates.to_series().shift(-20)
    stress = f.a.lt(5)
    pred, folds = sig.train_years(f, label, end, "2020-01-01", stress)
    assert folds[0]["last"] < "2020-01-01"
    assert folds[0]["rows"] == int(((end < "2020-01-01") & stress).sum())
    label[(end >= "2020-01-01") | ~stress] = 1
    again, _ = sig.train_years(f, label, end, "2020-01-01", stress)
    pd.testing.assert_series_equal(pred, again)
    with pytest.raises(ValueError):
        sig.train_years(f, label, dates.to_series(), "2020-01-01")


def test_no_backfill_lag_and_stale_credit_quotes():
    dates = pd.date_range("2020-01-01", periods=11)
    x = pd.Series([10., 22.], index=dates[[0, 4]])
    out = sig.asof(x, dates, 5, 7)
    assert out.value.iloc[:5].isna().all() and out.value.iloc[5] == 10
    assert np.isnan(out.value.iloc[8]) and out.value.iloc[9] == 22
    assert out.observed.iloc[9] == dates[4]
    with pytest.raises(ValueError):
        sig.asof(x.iloc[::-1], dates, 5, 7)


def test_recovery_floor_is_conditional_and_risk_cap_always_binds():
    x = pd.DataFrame(dict(pressure=[True, False, True, True, True], vol20=.4,
        alarmP=[.1, .1, .4, .15, .1], reboundP=.7, trend10=[.01, .01, .01, .01, -.01]))
    np.testing.assert_allclose(sig.size(x, True), [.75, .4, .2, .4, .4])
    np.testing.assert_allclose(sig.size(x, False), [.4, .4, .2, .4, .4])


def test_industry_and_single_caps_and_infeasible_remainder():
    sector = np.repeat(list("ABCDEFG"), [35, 10, 10, 10, 10, 10, 15])
    vol = np.linspace(.08,.45,len(sector))
    for stress, single, industry in [(True,.014,.16), (False,.016,.18)]:
        w = budget.weights(vol, sector, stress, True)
        assert w.max() <= single+1e-12
        assert pd.Series(w).groupby(sector).sum().max() <= industry+1e-12
        assert w.sum() <= 1+1e-12
    assert budget.weights(vol, np.repeat("A",len(vol)), True, True).sum() == pytest.approx(.16)
    np.testing.assert_allclose(budget.allocate([10,1,1], [.1, .6,.6]), [.1,.45,.45])
    with pytest.raises(ValueError):
        budget.allocate([.5,np.nan], [1.,1.])


def test_future_industry_price_changes_cannot_affect_allocation():
    days = pd.bdate_range("2021-01-01", periods=150)
    rng = np.random.default_rng(3)
    px = pd.DataFrame((1+rng.normal(0,.01,(150,10))).cumprod(axis=0), index=days, columns=["SPY",*sig.SECTORS])
    close = px[["XLF","XLI"]].rename(columns={"XLF":"A","XLI":"B"})
    cohort = pd.DataFrame({"symbol":["A","B"], "date":days[130]})
    before = budget.classify(px, close, cohort)
    px.iloc[131:] *= 2
    close.iloc[131:] *= .01
    after = budget.classify(px, close, cohort)
    assert before[0].tolist() == ["XLF", "XLI"]
    for a,b in zip(before, after):
        np.testing.assert_array_equal(a,b)


def test_election_calendar_control_and_same_day_return_are_distinct():
    dates = [r for r in events.politics() if r["gained"] and r["control"] == "D"]
    assert [r["date"] for r in dates] == ["1987-01-03","2007-01-03","2021-01-20"]
    assert [r["date"] for r in dates if r["bothFlipped"]] == ["2007-01-03"]
    assert events.election_day(2020) == pd.Timestamp("2020-11-03")
    assert events.election_day(2022) == pd.Timestamp("2022-11-08")
    index = pd.Series(1., index=pd.bdate_range("2019-01-01","2021-01-01"))
    index.loc["2020-01-03":] = 2.
    window = events.six_months(index,"2020-01-03")
    assert window["change"] == 0 and window["after"] == 0
    assert window["start"] == "2020-01-06" and window["end"] == "2020-07-03"


def test_quote_moves_use_trading_days_not_imputed_zeros_or_oil_ratios():
    x = pd.Series([1, -3, -1, 0, 1, 2, 3], index=pd.bdate_range("2020-01-02", periods=7))
    assert events.move(x, x.index[0], False)["value"] == 6.
    assert events.move(x, x.index[1], False) is None
    assert events.move(x, "2018-01-01", False) is None
    assert events.move(x.abs()+1, x.index[0], True)["value"] == 0.


def test_api_readonly_release_and_changed_content_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(strategy_lab, "ROOT", tmp_path)
    app = FastAPI()
    frontend.mount_frontend(app)
    client = TestClient(app)
    url = "/api/v1/system-risk"
    assert client.get("/system-risk").status_code == 200
    assert client.get(url).status_code == 404 and not list(tmp_path.iterdir())
    folder = tmp_path/"round5"
    folder.mkdir()
    tables = {key:pd.DataFrame(dict(date=["2000-01-01"], model=["one"],symbol=["A"],portid=["port"]))
              for key in ["ledger","weights","cases","politics","macroScores","ships"]}
    study.publish(folder, {"passed":False}, tables)
    doc = client.get(url).json()
    assert not doc["passed"] and len(doc["version"]) == 16
    assert client.get(url+"/cases.csv").content == tables["cases"].to_csv(index=False).encode()
    assert client.get(url+"/report.csv").status_code == 422
    assert client.post(url).status_code == 405
    db = sqlite3.connect(folder/"review.sqlite3")
    db.execute("UPDATE artifacts SET content=? WHERE name='report'", (json.dumps({}).encode(),))
    db.commit()
    db.close()
    assert client.get(url).status_code == 503


def test_event_context_excludes_event_closes_and_keeps_unknowns_null():
    days = pd.bdate_range("2021-01-18", periods=4)
    x = pd.DataFrame(index=days)
    for k in ["pmi", "china", "geo", "hormuz", "mandeb", "suez"]:
        x[k] = np.arange(4.) if k in ("pmi","china","geo") else np.nan
        x[k+"Date"] = days
    assert events.context_before(x, days[0]) is None
    row = events.context_before(x, "2021-01-20")
    assert row["asof"] == "2021-01-19" and row["pmi"] == 51
    assert row["hormuz"] is None and row["suezDate"] is None
