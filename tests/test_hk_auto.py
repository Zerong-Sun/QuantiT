from datetime import datetime
import json
import pytest

pytest.importorskip("exchange_calendars")
from scripts import hk_auto as a


def test_slots():
    assert a.schedule("2026-12-19") == []
    assert a.schedule("2026-12-24") == ["09:35", "10:35", "11:35", "11:45", "12:20"]
    assert a.due(datetime(2026, 12, 17, 15, 46, tzinfo=a.HK)) == (
        "2026-12-17",
        "15:45",
        False,
    )
    assert a.due(datetime(2026, 12, 21, 9, 10, tzinfo=a.HK)) == (
        "2026-12-18",
        "16:20",
        True,
    )


def test_once(tmp_path, monkeypatch):
    monkeypatch.setattr(a, "HOME", tmp_path)
    (tmp_path / "history").mkdir()
    book, _ = a.engine.load()
    calls = []

    def fake(day, final):
        calls.append(day)
        return book

    monkeypatch.setattr(a, "book_for", fake)
    for minute in [35, 37, 38]:
        a.tick(datetime(2026, 12, 17, 9, minute, tzinfo=a.HK), version="V1")
    first = json.loads((tmp_path / "report.json").read_text())
    assert len(calls) == 1 and not first["final"]
    a.tick(datetime(2026, 12, 17, 16, 25, tzinfo=a.HK), version="V1")
    end = json.loads((tmp_path / "report.json").read_text())
    assert end["final"] and end["holds"] == first["holds"] and len(end["history"]) == 2
    assert end["equity"] == pytest.approx(1063757, abs=1)
    assert end["entries"] == [] and end["exits"] == []
    assert len(end["holds"]) == 5 and all(x["action"] != "拟开仓" for x in end["picks"])
    assert len(list((tmp_path / "history").glob("*.json"))) == 2


def test_close_and_next_open(tmp_path, monkeypatch):
    monkeypatch.setattr(a, "HOME", tmp_path)
    (tmp_path / "history").mkdir()
    raw = json.loads((a.SEED / "bars.json").read_text())
    calls = []

    def fixture(codes, day, previous, final=False):
        calls.append((day, final))
        if final:
            return {t: raw[t][-1] for t in codes}
        # Flat open following the frozen session.
        return {
            t: [day, previous[t], previous[t], previous[t], previous[t], 100]
            for t in codes
        }

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 17, 16, 22, tzinfo=tz)

    monkeypatch.setattr(a, "datetime", Clock)
    monkeypatch.setattr(a, "live", fixture)
    a.tick(Clock.now(a.HK), version="V1")
    first = json.loads((tmp_path / "report.json").read_text())
    assert first["final"]
    a.tick(datetime(2026, 12, 18, 9, 36, tzinfo=a.HK), version="V1")
    second = json.loads((tmp_path / "report.json").read_text())
    assert calls == [("2026-12-17", True), ("2026-12-18", False)]
    assert {h["code"] for h in second["entries"]} == {
        x["code"] for x in first["picks"] if x["action"] == "拟开仓"
    }
    assert {h["code"] for h in second["exits"]} == {
        x["code"] for x in first["holds"] if x["reason"]
    }

def test_switch_v2(tmp_path, monkeypatch):
    monkeypatch.setattr(a, "HOME", tmp_path)
    (tmp_path / "history").mkdir()
    a.write(tmp_path / "report.json", dict(key="2026-12-17_1510", day="2026-12-17", holds=[{}]))
    raw = json.loads((a.SEED / "bars.json").read_text())
    def fixture(day, final):
        if day == "2026-12-18" and raw["HSI"][-1][0] != day:
            for rows in raw.values():
                rows.append([day, *rows[-1][1:6]])
        return raw
    monkeypatch.setattr(a, "quotes_for", fixture)
    def scan(d,h,m):
        a.tick(datetime(2026,12,d,h,m,tzinfo=a.HK))
        return json.loads((tmp_path / "report.json").read_text())
    first=scan(17,15,10)
    assert first["version"]=="V2" and first["holds"]==[] and first["equity"]==1e6
    assert (tmp_path / "archive-V1-2026-12-17_1510.json").exists()
    end=scan(17,16,25)
    assert end["final"] and end["regime"]=="只做空"
    opened=scan(18,9,36)
    assert [x["code"] for x in opened["entries"]]==[x["code"] for x in end["picks"] if x["action"]=="拟开仓"]==["06690"]
    assert opened["equity"]-1e6==pytest.approx(opened["holds"][0]["pnl"])
    assert scan(18,10,36)["entries"]==opened["entries"]
