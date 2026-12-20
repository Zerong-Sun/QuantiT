import csv
from datetime import date

import pytest

from scripts.audit_us_membership import aliases, download, match_filing, monthly, save_csv


def test_monthly_uses_only_previous_month_end_and_never_fills_unknown(tmp_path):
    data = [(date(2020, 1, 20), {"A"}), (date(2020, 2, 1), {"B"}), (date(2020, 2, 29), {"C"})]
    rows = list(monthly(data, ["A", "B", "C"], date(2020, 1, 1), date(2020, 4, 1), date(2020, 2, 29)))
    assert [row[1] for row in rows] == [{}, {"A": 1, "B": 0, "C": 0}, {"A": 0, "B": 0, "C": 1}, {}]
    save_csv(
        tmp_path / "test.csv", ["month", "A", "B", "C"], [dict(month=str(r[0]), **r[1]) for r in rows]
    )
    with (tmp_path / "test.csv").open() as src:
        out = list(csv.DictReader(src))
    assert [row["A"] for row in out] == ["", "1", "0", ""]


def test_symbol_history_distinguishes_retired_shares_and_renames():
    assert aliases({"FB", "UTX", "DELL", "GOOGL"}, date(2013, 1, 1)) == {
        "META": "FB",
        "RTX": "UTX",
        "GOOGL": "GOOGL",
    }
    assert aliases({"XYZ", "DELL"}, date(2026, 1, 1)) == {"SQ": "XYZ", "DELL": "DELL"}


def test_event_matches_only_nearby_exchange_filing():
    doc = dict(
        name="Example",
        cik="0000000123",
        filings={
            "recent": {
                "form": ["25-NSE", "25-NSE", "8-K"],
                "filingDate": ["2021-02-01", "2024-01-03", "2024-01-02"],
                "accessionNumber": ["1", "2", "3"],
            }
        },
    )
    assert match_filing(doc, date(2024, 1, 2))["accession"] == "2"
    assert match_filing(doc, date(2023, 1, 1)) == {}


def test_corrupt_snapshot_rejected_without_fallback(tmp_path):
    path = tmp_path / "cache.csv"
    path.write_bytes(b"incomplete")
    with pytest.raises(ValueError, match="hash mismatch"):
        download(path, "unused", True, "invalid")
    with pytest.raises(FileNotFoundError):
        download(tmp_path / "missing.csv", "unused", True)
