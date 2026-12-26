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


def _closing(day, slot):
    return dict(day=day, slot=slot, final=True, stamp=day + " " + slot, rows=[],
                equity=1e6, cash=1e6, holds=[], orders=[], trades=[])


def test_once_and_isolated(tmp_path, monkeypatch):
    import wheel, json

    monkeypatch.setattr(wheel, "CACHE", tmp_path)
    base = {"version": "V2", "equity": 1234, "holds": [{"code": "00005"}]}
    wheel.write(tmp_path / "report.json", base)
    calls = []

    def fake(*args, **kwargs):
        calls.append(args)
        return _closing(args[0], args[1])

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
                dict(_closing("2026-12-18", "16:20"), orders=[dict(code="10001", stock="00700", qty=10000)]))
    for day in price.index:
        wheel.publish_one_day(day, "16:20", True, pd.Timestamp(day), cal, [])
    last = json.loads((folder / "2026-12-22.json").read_text())
    assert not last["holds"]
    assert last["trades"][0]["pnl"] == pytest.approx(137)
    assert not (tmp_path / "2026-12-22.json").exists()


def _call_quote(close, opening=.2, volume=1e6):
    return {"11111": pd.Series(dict(open=opening, volume=volume, close=close))}


def _call_order():
    return dict(orders=[dict(code="11111", side=1, stock="00700", qty=10000,
                             exit_policy="call_flex10", deadline="2027-01-13")])


@pytest.mark.parametrize("offset", range(1, 11))
def test_call_can_sell_on_any_of_ten_opens(offset):
    book = _call_order()
    for i in range(offset):
        price = .17 if i == offset - 1 and offset < 10 else .2
        book = ledger(book, str(i), _call_quote(price))
        assert not book["trades"]
    order = book["holds"][0]
    assert order["exit_signal"] == str(offset - 1)
    assert order["exit_reason"] == ("limit" if offset == 10 else "stop")
    traded = ledger(book, str(offset), _call_quote(.45, opening=.165))
    assert not traded["holds"] and traded["trades"][0]["age"] == offset
    assert traded["trades"][0]["sell"] == .165
    assert traded["trades"][0]["pnl"] == pytest.approx(10000*(.165*.985 - .2*1.015))


def test_call_uses_only_frozen_closes_and_locks_first_sell():
    book = ledger(_call_order(), "T", _call_quote(.25))
    assert book["holds"][0]["peak"] == .25
    preview = ledger(book, "1", _call_quote(.10), final=False)
    assert "exit_reason" not in preview["holds"][0]
    # No trade cannot update the peak or trigger a sale at a stale price.
    book = ledger(book, "1", _call_quote(.10, volume=0))
    assert book["holds"][0]["mark"] == .25 and "exit_reason" not in book["holds"][0]
    book = ledger(book, "2", _call_quote(.225))
    assert book["holds"][0]["exit_reason"] == "trail"
    book = ledger(book, "3", _call_quote(.32, opening=0))
    book = ledger(book, "4", _call_quote(.16, volume=0))
    sale = ledger(book, "5", _call_quote(.18, opening=.3))["trades"][0]
    assert sale["exit_signal"] == "2" and sale["exit_delay"] == 2
    assert sale["exit_reason"] == "trail" and sale["sell"] == .3


def test_call_waits_through_suspension_after_limit():
    book = ledger(_call_order(), "0", _call_quote(.2))
    for day in range(1, 12):
        book = ledger(book, str(day), _call_quote(.1, volume=0))
        assert not book["trades"]
    sale = ledger(book, "12", _call_quote(.2))["trades"][0]
    assert (sale["exit_reason"], sale["exit_signal"], sale["exit_delay"]) == ("limit", "9", 2)


def test_only_new_main_aa_calls_use_flexible_window(tmp_path, monkeypatch):
    import wheel
    import exchange_calendars as xc

    cal = xc.get_calendar("XHKG")
    rows = [dict(stock="00700", side=1, move=.09), dict(stock="09988", side=-1, move=.08)]
    monkeypatch.setattr(wheel.requests, "get", lambda *a, **kw: type("Response", (), {
        "content": b"", "raise_for_status": lambda self: None})())
    monkeypatch.setattr(wheel, "roster", lambda content: pd.DataFrame({"stock": ["00700", "09988"]}))
    monkeypatch.setattr(wheel, "shortlist", lambda stock, side, *a: [
        dict(stock=stock, side=side, code="11111" if side == 1 else "22222", qty=10000)])

    def orders(day, hold=3):
        return wheel.scan(day, "16:20", True, pd.Timestamp(day), cal, rows=rows,
                          folder=tmp_path, start=day, hold=hold)["orders"]

    assert all("exit_policy" not in p for p in orders("2026-12-24") + orders("2026-12-28", 1))
    call, put = orders("2026-12-28")
    assert call["exit_policy"] == "call_flex10" and call["deadline"] == "2027-01-13"
    assert "exit_policy" not in put
    late = wheel.scan("2026-12-28", "16:20", True, pd.Timestamp("2026-12-29 09:00"),
                      cal, rows=rows, folder=tmp_path, start="2026-12-28")
    assert late["call_missed"] and late["orders"] == [put]
    # A missed session must settle an earlier instruction without adding a signal.
    wheel.write(tmp_path/"2026-12-28.json", dict(_closing("2026-12-28", "16:20"), orders=[call]))
    bars = pd.DataFrame(dict(open=[.2, .185, .22], close=[.15, .22, .23], volume=1e6),
                        index=["2026-12-29", "2026-12-30", "2026-12-31"])
    monkeypatch.setattr(wheel, "daily", lambda code: bars.copy())
    record = wheel.scan("2026-12-31", "12:20", True, pd.Timestamp("2026-12-31"), cal,
                        rows=[], folder=tmp_path)
    assert record["trades"][0]["exit_signal"] == "2026-12-29"
    assert record["trades"][0]["exit"] == "2026-12-30"
    assert record["trades"][0]["reconstructed"]
    assert not record["orders"] and not record["holds"]


@pytest.mark.parametrize("bad", [float("inf"), float("nan"), -1])
def test_invalid_volume_is_not_evidence_of_a_fill_or_suspension(bad):
    with pytest.raises(ValueError, match="成交量"):
        ledger(_call_order(), "T", _call_quote(.2, volume=bad))
    pending = ledger(_call_order(), "T", _call_quote(.15))
    with pytest.raises(ValueError, match="成交量"):
        ledger(pending, "1", _call_quote(.18, volume=bad))


def test_preview_does_not_spend_a_day_of_exit_delay_and_cannot_sell_at_signal_open():
    pending = ledger(_call_order(), "2026-12-29", _call_quote(.15))
    with pytest.raises(ValueError):
        ledger(pending, "2026-12-29", _call_quote(.2))
    preview = ledger(pending, "2026-12-30", _call_quote(.2, volume=0), final=False)
    assert not preview["holds"][0].get("exit_delay")
    final = ledger(pending, "2026-12-30", _call_quote(.2, volume=0))
    assert final["holds"][0]["exit_delay"] == 1
    with pytest.raises(ValueError):
        ledger({**final, "day": "2026-12-30"}, "2026-12-30", _call_quote(.2))


def test_live_shortlist_requires_five_consecutive_hk_sessions(tmp_path, monkeypatch):
    import exchange_calendars as xc
    import wheel

    cal = xc.get_calendar("XHKG")
    day = "2026-12-28"
    monkeypatch.setattr(wheel.requests, "get", lambda *a, **kw: type("Response", (), {
        "content": b"", "raise_for_status": lambda self: None})())
    monkeypatch.setattr(wheel, "roster", lambda _: pd.DataFrame(
        dict(stock="00700", side=1, lot=10000, expiry=pd.Timestamp("2027-04-12")), index=["11111"]))
    dates = ["2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23", day]
    monkeypatch.setattr(wheel, "daily", lambda code: pd.DataFrame(
        dict(volume=1e7, close=.2), index=dates))

    def signal(now):
        return wheel.scan(day, "16:20", True, pd.Timestamp(now), cal, folder=tmp_path, start=day,
                          rows=[dict(stock="00700", move=.09, side=1)])

    assert signal("2026-12-28 17:00")["orders"] == []
    dates.insert(-1, "2026-12-24")  # Half-day is a full session. Christmas is closed.
    assert len(signal("2026-12-28 17:00")["orders"]) == 1
    assert signal("2026-12-29 01:00Z")["orders"] == []


@pytest.mark.parametrize("suffix", [".json", "_1620.json"])
def test_final_publication_recovers_either_copy_without_rescanning(tmp_path, monkeypatch, suffix):
    import json
    import wheel

    day = "2026-12-28"
    original = _closing(day, "16:20")
    monkeypatch.setattr(wheel, "CACHE", tmp_path)
    wheel.write(tmp_path / "report.json", {"version": "V2"})
    wheel.write(tmp_path / (day + suffix), original)
    monkeypatch.setattr(wheel, "publish_one_day", lambda *a: None)
    monkeypatch.setattr(wheel, "scan", lambda *a, **kw: pytest.fail("final signal was already frozen"))
    wheel.publish(tmp_path, None, None, lambda _: (day, "16:20", True))
    for filename in (day+".json", day+"_1620.json"):
        assert json.loads((tmp_path / filename).read_bytes()) == original
    wheel.write(tmp_path / (day+".json"), dict(original, equity=1.))
    wheel.publish(tmp_path, None, None, lambda _: (day, "16:20", True))
    assert "error" in json.loads((tmp_path / "report.json").read_bytes())["wheel"]
    assert json.loads((tmp_path / (day+".json")).read_bytes())["equity"] == 1.


def test_late_download_cannot_register_a_call(tmp_path, monkeypatch):
    import json
    import wheel
    import exchange_calendars as xc

    day = "2026-12-28"
    monkeypatch.setattr(wheel, "CACHE", tmp_path)
    wheel.write(tmp_path / "report.json", {"version": "V2"})
    wheel.write(tmp_path / "2026-12-24.json", _closing("2026-12-24", "12:20"))
    monkeypatch.setattr(wheel, "publish_one_day", lambda *a: None)
    monkeypatch.setattr(wheel, "refresh", lambda stock, *a: dict(
        stock=stock, move=.09, side=int(stock == "00700")))
    monkeypatch.setattr(wheel.requests, "get", lambda *a, **kw: type("Response", (), {
        "content": b"", "raise_for_status": lambda self: None})())
    monkeypatch.setattr(wheel, "roster", lambda _: pd.DataFrame({"stock": ["00700"]}))
    monkeypatch.setattr(wheel, "shortlist", lambda *a: _call_order()["orders"])
    monkeypatch.setattr(wheel, "_now", lambda: pd.Timestamp("2026-12-29 09:00:01+08:00"), raising=False)
    wheel.publish(tmp_path, pd.Timestamp("2026-12-29 08:59:48+08:00"), xc.get_calendar("XHKG"),
                  lambda _: (day, "16:20", True))
    frozen = json.loads((tmp_path / (day+".json")).read_bytes())
    assert frozen["orders"] == [] and frozen["call_missed"]


def test_new_session_uses_previous_half_day_slot_if_daily_file_is_missing(tmp_path, monkeypatch):
    import exchange_calendars as xc
    import wheel

    prev = _closing("2026-12-24", "12:20")
    prev["orders"] = [dict(code="11111", stock="00700", qty=10000, side=1)]
    wheel.write(tmp_path / "2026-12-24_1220.json", prev)
    monkeypatch.setattr(wheel, "daily", lambda code: pd.DataFrame(
        dict(open=.2, close=.21, volume=1e6), index=["2026-12-28"]))
    result = wheel.scan("2026-12-28", "16:20", True, pd.Timestamp("2026-12-28 16:25"),
                        xc.get_calendar("XHKG"), folder=tmp_path, rows=[])
    assert result["holds"][0]["code"] == "11111"
    assert result["holds"][0]["entry"] == "2026-12-28"
    assert (tmp_path/"2026-12-24.json").exists()


def test_one_incomplete_copy_never_replaces_a_ledger(tmp_path):
    import wheel

    data = _closing("2026-12-28", "16:20")
    del data["orders"]
    wheel.write(tmp_path / "2026-12-28_1620.json", data)
    with pytest.raises(ValueError, match="不完整"):
        wheel._publication(tmp_path, data["day"], data["slot"], True, lambda: pytest.fail())
    assert not (tmp_path / "2026-12-28.json").exists()
