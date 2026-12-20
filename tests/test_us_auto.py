import json
from datetime import datetime
import pytest
import pandas as pd
from scripts import us_auto as u


def test_time():
    assert u.schedule("2026-12-25") == []
    assert u.schedule("2026-11-27")[-2:] == ["12:45", "13:20"]
    assert u.due(datetime(2026, 12, 17, 8, 0, tzinfo=u.NY)) == (
        "2026-12-16",
        "16:20",
        True,
    )
    assert u.due(datetime(2026, 12, 17, 9, 41, tzinfo=u.NY)) == (
        "2026-12-17",
        "09:40",
        False,
    )
    assert u.schedule("2026-07-07")[0] == "09:40"


def test_once_and_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(u, "HOME", tmp_path)
    (tmp_path / "history").mkdir()
    now = datetime(2026, 12, 17, 8, 10, tzinfo=u.NY)
    u.tick(now)
    original = (tmp_path / "report.json").read_text()
    r = json.loads(original)
    assert r["equity"] == 1e6 and r["holds"] == []
    assert len(r["picks"]) and not any(x["action"] == "拟开仓" for x in r["picks"])
    monkeypatch.setattr(
        u, "quotes", lambda: (_ for _ in ()).throw(ValueError("offline"))
    )
    u.tick(now)
    with pytest.raises(ValueError, match="offline"):
        u.tick(now.replace(hour=10))
    assert original == (tmp_path / "report.json").read_text()


def test_signal_exec_and_causality(monkeypatch):
    x = pd.read_csv(u.ROOT / "seed.csv", header=[0, 1], index_col=0, parse_dates=True)
    p = u.focus(u.panel(x), 6)
    i = next(
        i
        for i, row in enumerate(p.orders["trend6", True][:-1])
        if any(s == p.state[i] for j, s in row)
    )
    start = str(x.index[i + 1].date())
    monkeypatch.setattr(u, "START", start)
    now = datetime(2026, 12, 17, 8, tzinfo=u.NY)
    a = u.report(x.iloc[: i + 1], "16:20", True, now)
    b = u.report(x.iloc[: i + 2], "09:40", False, now)
    plan = [t["code"] for t in a["picks"] if t["action"] == "拟开仓"]
    assert plan and {h["code"] for h in b["holds"]} == set(plan)
    assert len(plan) <= 3
    for h in b["holds"]:
        assert h["price"] == x[h["code"]].open.iloc[i + 1]
    assert b["daily"] == pytest.approx(sum(h["pnl"] for h in b["holds"]))
    assert a["equity"] == 1e6


def test_live_guard():
    with pytest.raises(ValueError):
        u.validate([1, 3, 1, 2, 0], 1)
    with pytest.raises(ValueError):
        u.validate([50, 51, 48, 49, 1000], 100)
    q = {"SPY": [""] * 40}
    q["SPY"][30] = "2026-12-17 15:44:00"
    with pytest.raises(ValueError):
        u.live(q, datetime(2026, 12, 17, 16, 21, tzinfo=u.NY), True, "2026-12-17")


def test_frozen_close(tmp_path, monkeypatch):
    monkeypatch.setattr(u, "HOME", tmp_path)
    stamp = datetime(2026, 12, 17, 16, 26, tzinfo=u.NY)
    seed = pd.read_csv(
        u.ROOT / "seed.csv", header=[0, 1], index_col=0, parse_dates=True
    )
    fixture = {}
    for t in u.CODES:
        row = [""] * 40
        row[30] = "2026-12-17 16:00:01"
        c = seed[t].close.iloc[-1]
        for j, v in zip([5, 33, 34, 3, 6], [c, c * 1.01, c * 0.99, c, 5000000]):
            row[j] = str(v)
        fixture[t] = row
    monkeypatch.setattr(u, "quotes", lambda: fixture)
    x = u.load("2026-12-17", True, stamp)
    assert x["AAPL"].open.iloc[-1] == seed["AAPL"].close.iloc[-1]
    monkeypatch.setattr(u, "quotes", lambda: pytest.fail("refetched frozen day"))
    pd.testing.assert_frame_equal(u.load("2026-12-17", True, stamp), x)
