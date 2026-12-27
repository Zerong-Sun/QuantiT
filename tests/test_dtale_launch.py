"""D-Tale launcher: argument handling, file loading, and missing extras."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from quantit.tools import dtale_launch
from quantit.tools.optional import INSTALL_HINT, MissingResearchTool


def test_parser_defaults():
    args = dtale_launch.build_parser().parse_args(["sample.parquet"])
    assert args.path == "sample.parquet"
    assert args.host == "127.0.0.1"
    assert args.port == 40000
    assert args.open_browser is True
    args = dtale_launch.build_parser().parse_args(["x.csv", "--table", "bars", "--no-open", "--limit", "5"])
    assert args.table == "bars" and args.open_browser is False and args.limit == 5


def test_load_csv_and_parquet(tmp_path: Path):
    frame = pd.DataFrame({"symbol": ["0700.HK", "0005.HK"], "close": [1.2, 3.4], "volume": [10, 0]})
    csv_path = tmp_path / "bars.csv"
    parquet_path = tmp_path / "bars.parquet"
    frame.to_csv(csv_path, index=False)
    frame.to_parquet(parquet_path, index=False)
    pd.testing.assert_frame_equal(dtale_launch.load_frame(csv_path), frame)
    loaded = dtale_launch.load_frame(parquet_path, limit=1)
    assert list(loaded["symbol"]) == ["0700.HK"]


def test_load_sqlite_table(tmp_path: Path):
    path = tmp_path / "quotes.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE bars(symbol TEXT, close REAL)")
        db.execute("INSERT INTO bars VALUES ('0700.HK', 320.5)")
        db.execute("CREATE TABLE other(x INTEGER)")
    with pytest.raises(ValueError, match="multiple tables"):
        dtale_launch.load_frame(path)
    loaded = dtale_launch.load_frame(path, table="bars")
    assert loaded.iloc[0]["symbol"] == "0700.HK"
    with pytest.raises(ValueError, match="Unknown SQLite table"):
        dtale_launch.load_frame(path, table="missing")


def test_missing_file_and_suffix(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        dtale_launch.load_frame(tmp_path / "nope.csv")
    bad = tmp_path / "notes.txt"
    bad.write_text("x")
    with pytest.raises(ValueError, match="Unsupported"):
        dtale_launch.load_frame(bad)


def test_missing_dtale_dependency(monkeypatch, tmp_path: Path):
    path = tmp_path / "bars.csv"
    pd.DataFrame({"a": [1]}).to_csv(path, index=False)

    def boom(module, extra_name=None):
        raise MissingResearchTool(f"D-Tale is not installed. Install optional research tools with: {INSTALL_HINT}")

    monkeypatch.setattr(dtale_launch, "require", boom)
    with pytest.raises(MissingResearchTool, match="research-tools"):
        dtale_launch.launch(path, open_browser=False)
