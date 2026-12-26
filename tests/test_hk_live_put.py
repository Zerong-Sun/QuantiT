"""Closed Hong Kong sessions, official monthly file rotation and exact put identity."""
from io import BytesIO
import json
from zipfile import ZipFile

import pandas as pd
import pytest

from quantit.research.hk_matrix import live_put


def quote(day, code="17000", **changes):
    row = dict(code=code, stock="00700", listed="2025-12-01", issuer="AA", direction="Put  ",
               kind="Standard ", currency="HKD", strike_ccy="HKD", strike=123, ratio=100,
               day=day, expiry="2026-04-05", close=.08, high=.09, low=.07, volume=7_000_000,
               turnover=500_000)
    return {**row, **changes}


def archive(rows):
    data = pd.DataFrame(rows).rename(columns={v: k for k, v in live_put.COLUMNS.items()})
    file = BytesIO()
    with ZipFile(file, "w") as z:
        text = data.to_csv(sep="\t", index=False) + "Footnote only\n"
        z.writestr("DW.csv", text.encode("utf-16"))
    return file.getvalue()


@pytest.fixture
def feed(monkeypatch):
    files = {}
    requests = []

    def get(url, **_):
        key = url.rsplit("/", 1)[-1]
        requests.append(key)
        raw = files[key]

        class Response:
            content = raw

            def raise_for_status(self):
                pass

        return Response()

    monkeypatch.setattr(live_put.requests, "get", get)
    return files, requests


def test_cross_year_window_includes_half_day_and_reuses_verified_inputs(tmp_path, feed):
    files, requests = feed
    days = ["2025-12-24", "2025-12-29", "2025-12-30", "2025-12-31", "2026-01-02"]
    rows = []
    for i, day in enumerate(days):
        rows.extend([
            quote(day), quote(day, "17001", expiry="2026-07-07"),  # 183 days from next session
            quote(day, "17002", expiry="2026-04-04", turnover=1_000_000),
            quote(day, "17003", expiry="2026-07-08", turnover=1_000_000),
            quote(day, "17004", direction="Call", turnover=8_000_000),
            quote(day, "17005", turnover=9_000_000, volume=0 if i == 1 else 1_000_000),
            quote(day, "17006", turnover=10_000_000, listed="2026-01-02" if i == 4 else "2025-12-01"),
            quote(day, "17007", turnover=9_000_000 if i >= 3 else 199_999),
            quote(day, "17008", turnover=50_000_000, currency="USD"),
        ])
    files["DW12.zip"] = archive([r for r in rows if r["day"] < days[-1]])
    files["DW01.zip"] = archive([r for r in rows if r["day"] == days[-1]])
    out = live_put.load(tmp_path, days[-1], ["0700.HK", "0005.HK"])
    assert json.loads(json.dumps(out, allow_nan=False)) == out
    assert list(out["picks"]) == ["0700.HK"]
    assert out["meta"]["sessions"] == days and out["meta"]["entry"] == "2026-01-05"
    pick = out["picks"]["0700.HK"]
    assert (pick["code"], pick["dte"], pick["qualified"], pick["median5"]) == ("17000", 90, 2, 500_000)
    assert requests == ["DW12.zip", "DW01.zip"]
    files.clear()
    assert live_put.load(tmp_path, days[-1], ["0700.HK"]) == out
    assert live_put.settlements(tmp_path, days[-1], [pick["contract"]]) == {pick["contract"]: .08}
    assert len(requests) == 2
    assert len(list((tmp_path / live_put.CACHE).rglob("*.zip"))) == 2
    assert not (tmp_path / live_put.FOLDER / "hkex").exists()


def test_missing_whole_session_never_substitutes_an_earlier_or_later_day(tmp_path, feed):
    files, requests = feed
    k = "17000/2025-12-01"
    files["DW01.zip"] = archive([quote("2026-01-02")])
    assert live_put.settlements(tmp_path, "2026-01-02", [k]) == {k: .08}
    files["DW01.zip"] = archive([quote("2026-01-02"), quote("2026-01-06")])
    with pytest.raises(ValueError, match="missing trading dates"):
        live_put.settlements(tmp_path, "2026-01-05", [k])
    assert len(list((tmp_path / live_put.CACHE).rglob("*.zip"))) == 1
    files["DW01.zip"] = archive([quote("2026-01-02", close=.1), quote("2026-01-05", close=.2)])
    assert live_put.settlements(tmp_path, "2026-01-05", [k]) == {k: .2}
    assert live_put.settlements(tmp_path, "2026-01-02", [k]) == {k: .08}
    assert requests == ["DW01.zip"] * 3


def test_absent_inactive_and_reused_code_never_fill(tmp_path, feed):
    files, _ = feed
    day = "2026-01-02"
    files["DW01.zip"] = archive([
        quote(day), quote(day, "17001", close="-", volume=0, turnover=0),
        quote(day, "17002", direction="Call", close="-"),
    ])
    absent = ["17000/2025-12-31", "17001/2025-12-01", "17002/2025-12-01", "17003/2025-12-01"]
    assert live_put.settlements(tmp_path, day, absent) == dict.fromkeys(absent)
    with pytest.raises(ValueError, match="contract"):
        live_put.settlements(tmp_path, day, ["17000"])
    with pytest.raises(ValueError, match="closed"):
        live_put.settlements(tmp_path, "2026-01-01", [])


@pytest.mark.parametrize("rows, error", [
    ([quote("2025-01-02")], "URLs rotate annually"),
    ([quote("2026-01-02")] * 2, "duplicate"),
    ([quote("2026-01-02", close="-")], "closing price"),
    ([quote("2026-01-02", turnover="-")], "volume or turnover"),
    ([quote("2026-01-02", volume=0)], "missing all market trades"),
    ([quote("2026-01-02", strike=0)], "put terms"),
    ([quote("2026-01-02", ratio=-10)], "put terms"),
    ([quote("2026-01-02", strike_ccy="-")], "put terms"),
    ([quote("2026-01-02", issuer="  ")], "put terms"),
])
def test_bad_archive_never_committed(tmp_path, feed, rows, error):
    files, _ = feed
    files["DW01.zip"] = archive(rows)
    with pytest.raises(ValueError, match=error):
        live_put.settlements(tmp_path, "2026-01-02", ["17000/2025-12-01"])
    assert not list(tmp_path.rglob("*.zip"))


def test_modified_cache_fails_closed(tmp_path, feed):
    files, _ = feed
    day = "2026-01-02"
    files["DW01.zip"] = archive([quote(day)])
    live_put.settlements(tmp_path, day, [])
    cache = next(tmp_path.rglob("*.zip"))
    cache.write_bytes(archive([quote(day, close=.12)]))
    with pytest.raises(ValueError, match="digest"):
        live_put.settlements(tmp_path, day, [])


def test_pinned_archive_with_a_hole_does_not_block_a_corrected_snapshot(tmp_path, feed):
    files, requests = feed
    contract = "17000/2025-12-01"
    files["DW01.zip"] = archive([quote("2026-01-02"), quote("2026-01-06")])
    assert live_put.settlements(tmp_path, "2026-01-06", [contract])[contract] == .08
    files["DW01.zip"] = archive([quote("2026-01-02"), quote("2026-01-05", close=.11),
                                quote("2026-01-06", close=.20)])
    for _ in range(2):
        assert live_put.settlements(tmp_path, "2026-01-05", [contract])[contract] == .11
        assert live_put.settlements(tmp_path, "2026-01-06", [contract])[contract] == .08
    assert requests == ["DW01.zip"] * 2
    assert len(list(tmp_path.rglob("*.zip"))) == 2
