"""Offline checks for the broad screen. No live quotes or account data needed."""

import json
import pandas as pd
from scripts import hk_market_scan as scan


def test_universe_filters():
    rows = pd.DataFrame(index=range(5), columns=range(17))
    rows[0] = ["02526", "80001", "19999", "19998", "19997"]
    rows[2] = ["Equity", "Equity"] + ["Derivative Warrants"] * 3
    rows[16] = ["HKD", "CNY", "HKD", "HKD", "HKD"]
    rows[4] = "10,000"
    listing = "update\nheader\n" + "\n".join(
        "\t".join(
            [
                code,
                "AB",
                "02526",
                side,
                "Standard",
                "01-09-2026",
                end,
                "HKD",
                "32",
                "10",
                "-",
                "-",
                "-",
                "-",
                "HKD",
            ]
        )
        for code, side, end in [
            ("19999", "Call", "31-05-2027"),
            ("19998", "Put", "31-05-2027"),
            ("19997", "Call", "01-01-2027"),
        ]
    )
    stocks, calls = scan.universe(rows, listing, pd.Timestamp("2026-12-23"))
    assert stocks == {"02526"}
    assert list(calls.index) == ["19999"]
    assert calls.at["19999", "lot"] == 10000
    for currency in ["-", "USD"]:
        conflicting = listing.replace("\tHKD\n", f"\t{currency}\n")
        assert scan.universe(rows, conflicting, pd.Timestamp("2026-12-23"))[1].empty


def test_quotes_reject_invalid_stale_or_unrequested_rows(monkeypatch):
    def line(code, price="11", day="2026/12/22"):
        fields = ["0"] * 38
        fields[2:7] = [code, price, "10", "10", "100"]
        fields[30] = day + " 13:10:00"
        fields[33:35] = ["12", "9"]
        return "~".join(fields)

    lines = [
        line("00700"), line("00100", "NaN"), line("00200", "13"),
        line("00300", day="2026/12/21"), line("00400"),
    ]
    monkeypatch.setattr(scan, "get", lambda url: "\n".join(lines).encode())
    result = scan.quotes(["00700", "00100", "00200", "00300"], "2026-12-22")
    assert set(result) == {"00700"}
    assert result["00700"]["time"] == "13:10:00"
    json.dumps(result, allow_nan=False)


def test_liquidity(monkeypatch):
    dates = ["20261216", "20261217", "20261218", "20261221", "20261222"]
    data = [dict(date=d, data=["1600 0.1 3000000"]) for d in dates[:-1]]
    monkeypatch.setattr(
        scan, "get", lambda url: json.dumps({"data": {"hk19999": {"data": data}}})
    )

    def check(p):
        return scan.check_contract("19999", dict(price=p, volume=5000000), 10000, dates)

    assert check(0.1)
    assert not check(0.079)
    data[1]["data"] = ["1600 NaN 3000000"]
    assert check(0.1) is None
    data[1]["data"] = ["1600 0.12 0"]
    assert not check(0.1)
    data.pop()
    assert check(0.1) is None
