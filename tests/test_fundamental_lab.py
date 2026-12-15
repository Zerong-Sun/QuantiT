"""Offline regression tests for the research-only annual-report views."""

import json

import numpy as np
import pandas as pd

from quantit.research.fundamental_lab import align, annual, market_views, rank_ic


def test_known_date_requires_notice_honors_revision_and_expires():
    inputs = [
        dict(
            REPORT_DATE="2021-12-31",
            NOTICE_DATE="2022-02-02",
            UPDATE_DATE="2022-03-01",
            ROEJQ=12,
            JYXJLYYSR=0.21,
            XSJLL=8,
        ),
        dict(REPORT_DATE="2022-12-31", UPDATE_DATE="2023-03-01", ROEJQ=23),
        dict(REPORT_DATE="2022-03-31", NOTICE_DATE="2022-04-01", ROEJQ=34),
    ]
    reports = annual(inputs, "cn")
    assert len(reports) == 1
    view = align(reports, pd.to_datetime(["2022-03-01", "2022-03-02", "2024-02-01"]))
    assert view.roe.isna().tolist() == [True, False, True]
    assert view.cash_gap.iloc[1] == 13


def test_late_older_filing_does_not_replace_newer_or_leak_into_change():
    inputs = [
        dict(REPORT_DATE="2020-12-31", NOTICE_DATE="2022-06-01", ROEJQ=30),
        dict(REPORT_DATE="2021-12-31", NOTICE_DATE="2022-04-01", ROEJQ=10),
        dict(REPORT_DATE="2023-12-31", NOTICE_DATE="2024-04-01", ROEJQ=20),
        dict(REPORT_DATE="2024-12-31", NOTICE_DATE="2025-04-01", ROEJQ=24),
    ]
    reports = annual(inputs, "cn")
    assert reports.roe_delta.dropna().tolist() == [4]
    assert align(reports, pd.to_datetime(["2022-07-01"])).roe.iloc[0] == 10


def test_rank_ic_requires_matched_symbols_and_months():
    values = pd.DataFrame(np.tile(np.arange(15), (12, 1)))
    assert rank_ic(values, -values) == (-1.0, 12)
    assert rank_ic(values, values.iloc[:-1]) == (None, 11)
    assert rank_ic(values, values.iloc[:, :-1]) == (None, 0)
    assert rank_ic(values, values * 0) == (None, 0)


def test_hk_fiscal_series_is_not_tradable_and_missing_is_not_zero():
    raw = {
        str(i): annual([dict(REPORT_DATE="2025-06-30", DATE_TYPE_CODE="001", ROE_AVG=x)], "hk")
        for i, x in enumerate([0, 8, 12, None, np.inf])
    }
    result = market_views(raw, {}, "hk", pd.Timestamp("2026-12-15"))
    json.dumps(result, allow_nan=False)
    view = result["roe"]
    assert view["axis"] == "fiscalYear" and view["ic"] is None
    assert view["series"] == [{"date": "2025-12-31", "value": 8}]
    assert view["n"] == 3 and view["top"][0]["value"] == 12
    assert annual([dict(REPORT_DATE="2025-12-31")], "us").empty
