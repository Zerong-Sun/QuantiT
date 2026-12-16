import pandas as pd
import pytest

from scripts.next_hk_quality import dated, valuations


def test_later_duplicate_and_exact_december_match():
    rows = [{"REPORT_DATE": "2024-12-31", "ROA": 4}, {"REPORT_DATE":"2024-09-30"}]
    documents = [
        {"title":"Annual report 2024", "time":"31/03/2025 19:00"},
        {"title":"2024 Annual Report (printed)", "time":"29/04/2025 19:00"},
        {"title":"2024 Annual Results", "time":"01/05/2025 19:00"},
    ]
    d = dated(rows, documents)
    assert d.available.tolist() == [pd.Timestamp("2025-04-30")]
    assert d.roa.tolist() == [4]


def test_ambiguous_titles_and_disclosure_dates_are_rejected():
    for title, stamp in [
        ("Annual report","03/04/2025 17:00"),
        ("Annual Report 2024/2025","03/04/2025 17:00"),
        ("Annual Report 2024","03/04/2024 17:00"),
        ("Annual Report 2024","03/04/2026 17:00"),
    ]:
        assert dated([{"REPORT_DATE":"2024-12-31"}],[{"title":title,"time":stamp}]).empty


def test_pb_delay_no_future_and_stale_expiry():
    dates=pd.to_datetime(["2024-01-31","2024-02-01","2024-02-29","2024-04-30"])
    p=valuations([["2024-01-01",4],["2024-02-01",2]],dates)
    assert pd.isna(p.iloc[0])
    assert p.iloc[1]==pytest.approx(.25)
    assert p.iloc[2]==pytest.approx(.25)
    assert pd.isna(p.iloc[3])
    assert valuations([["2024-01-01",-1]],dates).isna().all()
