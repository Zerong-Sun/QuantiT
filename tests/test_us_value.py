from scripts import us_auto as u
import value_us as v
import pandas as pd
from datetime import datetime
import json


def test_value_is_not_just_low_pe():
    now = datetime(2026, 12, 17, 10, 0, tzinfo=u.NY)
    meta = dict(size="spy", name="Example", value=True)
    bars = {
        str(d.date()): [100, 101, 99, 100, 500000]
        for d in pd.bdate_range(end="2026-12-16", periods=70)
    }
    quote = [""] * 60
    quote[30] = "2026-12-17 09:59:00"
    for k, x in zip(
        [3, 4, 33, 34, 6, 39, 51, 52], [101, 100, 101, 99, 500000, 9, 1.5, 3]
    ):
        quote[k] = str(x)

    def read():
        return v.analyse("EX", meta, quote, bars, "2026-12-17", "2026-12-16", now, None)

    assert read()["focus"]
    quote[39] = "-2"
    assert not read()["focus"]
    quote[39] = "9"
    meta["value"] = False
    assert not read()["focus"]
    meta["value"] = True
    bars["2026-12-16"][3] = 50
    assert read()["status"] == "价格待核"
    quote[30] = "2026-12-16 16:00:01"
    assert read()["status"] == "报价延迟"


def test_parallel_book(tmp_path, monkeypatch):
    monkeypatch.setattr(v, "HOME", tmp_path)
    monkeypatch.setattr(v, "DATA", tmp_path / "value")
    book = dict(holds=[{"code": "BAC"}], equity=99999, day="2026-12-17")
    path = tmp_path / "report.json"
    v.atomic(path, book)
    calls = []

    def fake(*args):
        calls.append(1)
        return dict(rows=[{"code": "XYZ"}], valid=1)

    monkeypatch.setattr(v, "scan", fake)
    for _ in range(2):
        v.publish("2026-12-17", "10:40", False, None, None)
    result = json.loads(path.read_text())
    assert len(calls) == 1 and result.pop("value")["valid"] == 1 and result == book
