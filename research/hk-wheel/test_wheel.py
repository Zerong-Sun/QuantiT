import pandas as pd
import numpy as np
import pytest
from wheel import ledger, shortlist, COST
from signals import features, signals
from policy import learn, select


def test_aa():
    d = pd.DataFrame(
        dict(
            ok=[True, True, True, False],
            move=[0.06, 0.059, 0.08, 0.09],
            ratio=[1.2, 1.3, 1, 2],
            turn=[-1, 1, 1, 1],
        )
    )
    assert list(signals(d, "turn", 0.06, 1.2)) == [-1, 0, 0, 0]


def test_features_causal():
    i = pd.date_range("2026-01-01", periods=2400, freq="h")
    f = pd.DataFrame(
        {
            "close": np.arange(2400) + 100.0,
            "open": 101.0,
            "low": 10.0,
            "high": 2600.0,
            "volume": 1e8,
        },
        index=i,
    )
    pd.testing.assert_frame_equal(features(f.iloc[:1920]), features(f).iloc[:80])


def test_ledger():
    prev = dict(orders=[dict(code="10001", qty=10000)])
    q = {"10001": pd.Series(dict(volume=100000, open=0.2, close=0.21))}
    b = ledger(prev, "1", q)
    assert b["equity"] == pytest.approx(1e6 - 2000 * (1 + COST) + 2100)
    for k in ["2", "3"]:
        b = ledger(b, k, q)
    assert len(b["holds"]) == 1
    q["10001"].volume = 0
    b = ledger(b, "4", q)
    assert b["holds"][0]["stale"]
    q["10001"].volume = 1e5
    b = ledger(b, "5", q)
    assert b["equity"] == pytest.approx(1e6 - 4000 * COST)
    assert len(b["trades"]) == 1 and not b["holds"]


def test_selection():
    day = pd.Timestamp("2026-12-17")
    nxt = day + pd.Timedelta(days=1)
    w = pd.DataFrame(
        dict(
            stock="01211",
            side=1,
            lot=5000,
            expiry=nxt + pd.to_timedelta([89, 90, 183, 184], unit="D"),
        ),
        index=list("abcd"),
    )

    def get(code):
        return pd.DataFrame(
            dict(close=0.2, volume=0 if code == "b" else 1e7),
            index=pd.date_range(end=day, periods=5),
        )

    assert shortlist("01211", 1, day, nxt, w, get)[0]["code"] == "c"
    assert not shortlist("01211", -1, day, nxt, w, get)


def test_policy_no_leak():
    x = pd.DataFrame(
        dict(
            exit=["2026-09"] * 19 + ["2026-10"],
            lower=90,
            mode="turn",
            move=0.06,
            hold=3,
            net=0.2,
        )
    )
    assert select(learn(x, "2026-10")) == 0
    assert select(learn(x, "2026-11")) == 3


def test_once_and_isolated(tmp_path, monkeypatch):
    import wheel, json

    monkeypatch.setattr(wheel, "CACHE", tmp_path)
    base = {"version": "V2", "equity": 1234, "holds": [{"code": "00005"}]}
    wheel.write(tmp_path / "report.json", base)
    calls = []

    def fake(*args):
        calls.append(args)
        return dict(equity=1000000, orders=[], holds=[])

    monkeypatch.setattr(wheel, "scan", fake)
    for _ in range(2):
        wheel.publish(tmp_path, None, None, lambda now: ("2026-12-17", "16:20", True))
    assert len(calls) == 1
    out = json.loads((tmp_path / "report.json").read_text())
    assert out.pop("wheel")["equity"] == 1000000
    assert out == base


def test_stress_cost_and_unrealized_fee():
    from optimize import metrics

    q = {"10001": pd.Series(dict(volume=100000, open=0.2, close=0.2))}
    b = ledger(dict(orders=[dict(code="10001", qty=10000)]), "1", q, cost=0.03)
    nav = pd.DataFrame(dict(equity=[1e6, b["equity"]]))
    result = metrics(nav, pd.DataFrame(), b["holds"], 0.03)
    assert result["pnl"] == pytest.approx(-120)
    b = ledger(b, "2", q, hold=1, cost=0.03)
    assert b["trades"][0]["pnl"] == pytest.approx(-120)


def test_training_gate():
    from optimize import select as choose

    rows = pd.DataFrame([
        dict(id=i, n=n, cost=c, ex_best=e, pnl=p)
        for i, n, e, p in [(0, 9, 200, 300), (1, 12, -5, 1), (2, 10, 2, -1)]
        for c in (0.015, 0.03)
    ])
    assert choose(rows) is None
    rows.loc[rows.id == 0, "n"] = 10
    assert choose(rows) == 0


def test_one_day_shadow(tmp_path, monkeypatch):
    import json
    import wheel
    import exchange_calendars as xcals

    monkeypatch.setattr(wheel, "CACHE", tmp_path)
    cal = xcals.get_calendar("XHKG")
    price = pd.DataFrame(dict(open=[0.2, 0.22], close=[0.21, 0.22], volume=1e5),
                         index=["2026-12-21", "2026-12-22"])
    monkeypatch.setattr(wheel, "daily", lambda code: price.copy())
    folder = tmp_path / "one_day"
    folder.mkdir()
    wheel.write(folder / "2026-12-18.json",
                dict(orders=[dict(code="10001", stock="00700", qty=10000)], holds=[]))
    for day in price.index:
        wheel.publish_one_day(day, "16:20", True, pd.Timestamp(day), cal, [])
    last = json.loads((folder / "2026-12-22.json").read_text())
    assert not last["holds"]
    assert last["trades"][0]["pnl"] == pytest.approx(137)
    assert not (tmp_path / "2026-12-22.json").exists()
