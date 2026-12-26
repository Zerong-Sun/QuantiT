"""HK shadow price alignment, frozen source checks and optional offline parity."""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from quantit.research.hk_matrix import live_equity as live
from quantit.research.hk_matrix import live_sources as src


def test_no_future_ex_date_or_mixed_price_basis():
    dates = pd.bdate_range("2026-12-14", periods=5)
    raw = pd.DataFrame(10., index=dates, columns=src.COLUMNS)
    rates = [dict(d="1900-01-01", f=".4"), dict(d="2026-12-16", f=".5"),
             dict(d="2026-12-18", f="1")]
    bars = src._adjust(raw, rates, dates[3])
    assert list(bars.open) == [8., 8., 10., 10.]
    assert list(bars.volume) == [10.]*4
    assert src._adjust(raw, rates, dates[1]).close.tolist() == [10., 10.]


def test_window_prices_isolated_and_incomplete(tmp_path, monkeypatch):
    start, end = "2026-12-22", "2026-12-24"
    frame = pd.DataFrame(dict(open=[100, 103, 105], close=[101, 102, 106], volume=1000),
                         index=pd.date_range(start, end))
    sample = {"0700.HK": frame, "0005.HK": frame.assign(volume=[0, 10, 10])}
    monkeypatch.setattr(src, "quotes", lambda folder, asof, symbols: sample)
    assert live.window_prices(tmp_path, end, start, sample, "open") == {
        "0700.HK": (100., 105.), "0005.HK": (None, 105.)}
    assert live.window_prices(tmp_path, end, start, sample, "close")["0700.HK"] == (101., 106.)
    frame.iloc[0, 2] = 0
    with pytest.raises(ValueError, match="No usable"):
        live.window_prices(tmp_path, end, start, sample, "open")
    sample["0700.HK"] = frame.iloc[:-1]
    with pytest.raises(ValueError, match="Incomplete"):
        live.window_prices(tmp_path, end, start, sample, "open")
    assert not list(tmp_path.iterdir())


def test_reject_future_and_bad_dates():
    for day in ["2026-12-26", "../2026-12-24", "2099-01-05"]:
        with pytest.raises(ValueError):
            src.date_key(day)


def test_data_retry_does_not_replace_verified_prices(tmp_path, monkeypatch):
    day = pd.Timestamp("2026-12-24")
    bars = pd.DataFrame(1., index=[day], columns=src.COLUMNS)
    requests = []

    def fetch(symbol, asof):
        requests.append(symbol)
        if len(requests) == 1:
            raise ValueError("incomplete")
        return bars

    monkeypatch.setattr(src, "_download", fetch)
    monkeypatch.setattr(src.time, "sleep", lambda _seconds: None)
    for _ in range(2):
        pd.testing.assert_frame_equal(src.quote(tmp_path, day, "0700.HK"), bars)
    assert len(requests) == 2


def test_requires_review_before_next_quarter(tmp_path, monkeypatch):
    from scripts import hsi_members

    table = pd.DataFrame([[1, 1]], index=["2027-03"], columns=["0001.HK", "0002.HK"])
    with pytest.raises(ValueError, match="expired"):
        live._extend(table, tmp_path, "2027-04")
    fake = b"verified notice"
    release = dict(stamp="20270220T174500", sha256=live.sha256(fake).hexdigest())
    (tmp_path/"hsi_reviews.json").write_text(json.dumps([release]))
    monkeypatch.setattr(src, "get", lambda url: fake)
    monkeypatch.setattr(hsi_members, "parse_pdf", lambda raw: (
        "2027-03-08", {"0001.HK", "0002.HK"}, {"0002.HK", "0003.HK"}))
    live._extend(table, tmp_path, "2027-04")
    assert table.loc["2027-03"].tolist() == [1, 1, 0]
    assert table.loc["2027-04"].tolist() == [0, 1, 1]
    assert "2027-07" not in table.index


def test_offline_frozen_day_score_parity():
    root = Path.home()/".quantit"
    archive = root/live.data.FOLDER/"20261226.sqlite3"
    wide = root/live.WIDE
    if not archive.exists() or not (wide/"members.csv").exists():
        pytest.skip("No local HK-Matrix inputs")
    day = pd.Timestamp(live.data.END)
    idx = pd.read_parquet(root/"indices_cache/_HSI_1d.parquet").loc[:day].tail(300)
    t = idx.index
    mem = live._members(wide, t)
    symbols = mem.columns[mem.tail(5).any()].tolist()
    files = {s: pd.read_parquet(wide/f"hk_{s}.parquet").reindex(t) for s in symbols}
    bars = [pd.DataFrame({k: w[x] for k, w in files.items()})
            for x in ("open", "close", "high", "low", "volume")]
    p = live._features(*bars, idx, mem[symbols], live.data.indicators(root, t),
                       live.data.financials(wide, pd.DatetimeIndex([day]), symbols))
    scores = live._score(p, live._weights(root))
    with live.closing(live.sqlite3.connect(archive.as_uri()+"?mode=ro", uri=True)) as db:
        expected = dict(db.execute("SELECT symbol, ic_context_20 FROM predictions WHERE day=?", (live.data.END,)))
        base = pd.read_sql("SELECT * FROM factors WHERE day=?", db,
                           params=(live.data.END,)).set_index("symbol")
    assert set(scores) == set(expected)
    rule = sum(base[p.groups[k]].mean(axis=1) for k in live.RULE.split("+"))/3
    for s, v in scores.items():
        assert v["ic"] == pytest.approx(expected[s], abs=1e-7)
        assert v["rule"] == pytest.approx(rule.at[s], abs=1e-7)
    q1 = live._members(wide, pd.to_datetime(["2026-12-24", "2027-01-04", "2027-03-31"]))
    assert q1.sum(axis=1).tolist() == [95, 95, 95]


@pytest.mark.parametrize("problem", ["stale", "future", "duplicate", "invalid", "reversed"])
def test_reject_bad_pinned_daily_bars_without_replacing_them(tmp_path, problem):
    day = pd.Timestamp("2026-12-24")
    bars = pd.DataFrame(1., index=pd.bdate_range(end=day, periods=2), columns=src.COLUMNS)
    if problem == "duplicate":
        bars.index = [day, day]
    elif problem == "reversed":
        bars = bars.iloc[::-1]
    elif problem == "invalid":
        bars.at[day, "volume"] = np.nan
    else:
        bars.index += pd.Timedelta(days=1 if problem == "future" else -1)
    target = tmp_path / "daily/0700.HK.parquet"
    target.parent.mkdir()
    original = bars.to_parquet()
    target.write_bytes(original)
    with pytest.raises(ValueError, match="0700.HK"):
        src.quote(tmp_path, day, "0700.HK")
    assert target.read_bytes() == original
