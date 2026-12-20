"""Regression tests for third-round selection, independent accounting, and read-only access."""
from hashlib import sha256
import sqlite3

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from quantit.api import frontend, strategy_lab
from quantit.research.strategy_lab import round3 as r3
from quantit.research.strategy_lab import round3_audit as audit


def test_stress_both_sides_trim_and_interval_required():
    years = [dict(net=.015, base=.01), dict(net=.02, base=.01)]
    case = dict(annual=.1, base=.07, drawdown=-.25, stress=.08, stressBase=.06,
                trimmed=.001, years=years, low=.0001)
    assert all(c["passed"] for c in r3.checks(case, case))
    for k, val in dict(stress=.06, drawdown=-.250001, annual=.07, trimmed=0, low=0, years=years[:1]).items():
        failed = [c for c in r3.checks(case, {**case, k: val}) if not c["passed"]]
        assert len(failed) == 1
    assert not r3.checks(dict(case, annual=-.01, base=-.05), case)[0]["passed"]


def test_independent_accounting_checks_drift_and_roll():
    # A doubles, B leaves the universe, C enters. Prior weights drift to 2/3, 1/3.
    w = pd.DataFrame([[.5,.5,0], [.5,0,.5]])
    values = pd.DataFrame([[2.,1.,np.nan], [1.,np.nan,1.]])
    net, stress, sides = audit.stock_returns(w, values)
    np.testing.assert_allclose(sides, [1., 2.])
    np.testing.assert_allclose(net, [1.5*.999-1, .999**2-1])
    np.testing.assert_allclose(stress, [1.5*.998-1, .998**2-1])
    with pytest.raises(ValueError):
        audit.stock_returns(w, values.mask(values.eq(2.)))
    net, stress, sides, gross, fees = audit.vx_returns(
        pd.Series([-1,-1,-1]), pd.Series(["old","old","new"]), pd.Series([1., -2., 0.]))
    np.testing.assert_array_equal(sides, [1,0,3])
    np.testing.assert_array_equal(gross, [-1000,2000,0])
    assert fees.sum() == 4*53
    assert (1+net).prod() == pytest.approx(1+(1000-4*53)/100000)
    assert (1+stress).prod() == pytest.approx(1+(1000-8*53)/100000)


def test_missed_or_reordered_dates_block_publication():
    d = pd.date_range("2023-02-01", periods=6)
    path = pd.DataFrame(dict(date=d[:-2], entry=d[1:-1], exit=d[2:]))
    audit.check_calendar(path, path)
    for wrong in (path.iloc[1:], path.iloc[::-1], path.drop(2)):
        with pytest.raises(ValueError):
            audit.check_calendar(wrong.reset_index(drop=True), path)
    with pytest.raises(ValueError):
        audit.check_calendar(path.drop(2).reset_index(drop=True), path.drop(2))


def _study():
    # The original control wins both periods. The best late candidate is not the one selected.
    models, all_rows = {}, []
    for key, role in [("guard","candidate"), ("peers","candidate"), ("path","candidate"),
                      ("old","control"), ("omit","ablation")]:
        models[key] = dict(role=role, title=key, description=key)
        for stage, start, n in [("validation","2020-01-01", 47), ("test","2024-01-01",35)]:
            dates = pd.date_range(start, freq="MS", periods=n)
            ret = .04 if key == "old" else .005 if stage == "validation" or key != "guard" else .025
            all_rows.append(pd.DataFrame(dict(stage=stage, model=key, entry=dates,
                date=dates-pd.Timedelta(days=1), exit=dates+pd.offsets.MonthBegin(),
                net=ret, base=.01, stress=ret-.002, stressBase=.009, turnover=.5)))
    doc = dict(kind="equity", version="a"*16, winner="path", models=models, note="test",
               factors=[dict(key=str(i), validation=.02, test=-.02) for i in range(6)],
               folds=[dict(year=y, cutoff=f"{y-1}-12-31", last=f"{y-1}-12-01", n=y) for y in range(2020,2027)])
    return doc, pd.concat(all_rows, ignore_index=True)


def test_controls_and_late_outperformance_cannot_select_winner():
    doc, ledger = _study()
    class CalendarOnly:
        @staticmethod
        def verify(path, *args):
            audit.check_calendar(path, path)
    report = r3.evaluate(doc, ledger, "equity", CalendarOnly())
    assert report["winner"] == "path"  # predeclared tie order, not JSON order
    selected = next(m for m in report["models"] if m["key"] == "path")
    assert not selected["passed"] and len(selected["checks"]) == 7
    assert selected["test"]["series"][-1]["stressBase"] == pytest.approx(1.009**35)
    assert all(not m["checks"] for m in report["models"] if m["key"] != "path")
    with pytest.raises(ValueError, match="ranking"):
        r3.evaluate(dict(doc, winner="guard"), ledger, "equity", CalendarOnly())
    doc["folds"][-1]["last"] = doc["folds"][-1]["cutoff"]
    with pytest.raises(ValueError, match="Training date"):
        r3.validate_design(doc, ledger, "equity")


def test_review_api_rejects_corruption_and_never_creates_a_db(tmp_path, monkeypatch):
    monkeypatch.setattr(strategy_lab, "ROOT", tmp_path)
    app = FastAPI()
    frontend.mount_frontend(app)
    client = TestClient(app)
    url = "/api/v1/round3"
    assert client.get("/round3").status_code == 200
    assert client.get(url).status_code == 404 and not list(tmp_path.iterdir())
    folder = tmp_path / "round3"
    folder.mkdir()
    db = sqlite3.connect(folder / "review.sqlite3")
    db.execute("CREATE TABLE artifacts(name, content, sha256)")
    for name, body in [("report", b'{"version":"1"}'), ("equity", b"date,net")]:
        db.execute("INSERT INTO artifacts VALUES(?,?,?)", (name, body, sha256(body).hexdigest()))
    db.commit()
    assert client.get(url).json()["version"] == "1"
    assert client.get(url + "/equity.csv").content == b"date,net"
    assert client.get(url + "/report.csv").status_code == 422
    assert client.post(url).status_code == 405
    db.execute("UPDATE artifacts SET content=?", (b"altered",))
    db.commit()
    db.close()
    assert client.get(url).status_code == 503
    assert client.get(url+"/equity.csv").status_code == 503


def test_daily_dip_invisible_in_month_end_marks():
    from quantit.research.strategy_lab.daily_risk import replay, risk

    dates = pd.bdate_range("2020-02-03", periods=3)
    day = pd.Timestamp("2020-01-31")
    weights = pd.DataFrame({"A": [1.]}, index=[day])
    closes = pd.DataFrame({"A": [100., 60., 101.]}, index=dates)
    opens = pd.DataFrame({"A": [100., 90., 101.]}, index=dates)
    panel = pd.DataFrame([dict(date=day, entry=dates[0], exit=dates[2], symbol="A",
                               entry_mark=100., exit_mark=101., cash_exit=0)])
    expected = pd.Series([1.01 * .999**2], index=[day])
    marked = replay(weights, closes, opens, panel, expected, {})
    assert expected.iloc[0] > 1.
    assert risk(marked)["drawdown"] == pytest.approx(-.4006)
    assert risk(marked)["trough"] == "2020-02-04"
    closes.iloc[1, 0] = np.nan
    with pytest.raises(ValueError, match="Missing daily close"):
        replay(weights, closes, opens, panel, expected, {})


def test_registered_input_changes_cannot_silently_republish(tmp_path):
    for file in r3.SHARED:
        (tmp_path/file).write_bytes(b"original")
    r3.register(tmp_path)
    r3.register(tmp_path)
    (tmp_path/"futures.sqlite3").write_bytes(b"later")
    with pytest.raises(ValueError, match="Registered"):
        r3.register(tmp_path)
    assert not (tmp_path/"round3/review.sqlite3").exists()
