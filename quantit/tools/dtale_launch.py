"""Launch a local D-Tale explorer on Parquet, CSV, or a SQLite table."""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

import pandas as pd

from quantit.tools.optional import require

SUPPORTED_SUFFIXES = {".parquet", ".pq", ".csv", ".sqlite", ".sqlite3", ".db"}


def build_parser(parser: argparse.ArgumentParser | None = None) -> argparse.ArgumentParser:
    parser = parser or argparse.ArgumentParser(
        description="Open a local D-Tale explorer for Parquet, CSV, or SQLite."
    )
    parser.add_argument("path", help="Parquet, CSV, or SQLite file")
    parser.add_argument("--table", default="", help="SQLite table name (required when the file has multiple tables)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=40000)
    parser.add_argument("--limit", type=int, default=0, help="Optional row cap after load; 0 keeps every row")
    parser.add_argument("--no-open", dest="open_browser", action="store_false", default=True)
    return parser


def sqlite_tables(path: Path) -> list[str]:
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        rows = db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    return [row[0] for row in rows]


def load_frame(path: str | Path, table: str = "", limit: int = 0) -> pd.DataFrame:
    """Load a DataFrame from Parquet, CSV, or a SQLite table. Read-only for SQLite."""
    source = Path(path).expanduser()
    if not source.is_file():
        raise FileNotFoundError(f"File not found: {source}")
    suffix = source.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise ValueError(f"Unsupported file type {suffix or '(none)'}. Use parquet, csv, or sqlite.")
    if suffix in {".parquet", ".pq"}:
        frame = pd.read_parquet(source)
    elif suffix == ".csv":
        frame = pd.read_csv(source)
    else:
        names = sqlite_tables(source)
        if not names:
            raise ValueError(f"No tables in SQLite file: {source}")
        chosen = table.strip()
        if not chosen:
            if len(names) != 1:
                raise ValueError("SQLite file has multiple tables; pass --table. Available: " + ", ".join(names))
            chosen = names[0]
        if chosen not in names:
            raise ValueError(f"Unknown SQLite table {chosen!r}. Available: " + ", ".join(names))
        with sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True) as db:
            frame = pd.read_sql_query(f'SELECT * FROM "{chosen.replace(chr(34), "")}"', db)
    if limit and limit > 0:
        frame = frame.head(int(limit))
    return frame


def launch(path: str | Path, *, table: str = "", host: str = "127.0.0.1", port: int = 40000,
           limit: int = 0, open_browser: bool = True):
    dtale = require("dtale", "D-Tale")
    frame = load_frame(path, table=table, limit=limit)
    session = dtale.show(frame, host=host, port=port, open_browser=open_browser)
    return session


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    session = launch(
        args.path,
        table=args.table,
        host=args.host,
        port=args.port,
        limit=args.limit,
        open_browser=args.open_browser,
    )
    url = getattr(session, "_main_url", None) or f"http://{args.host}:{args.port}"
    print(f"D-Tale explorer: {url}")
    if args.open_browser:
        print("Press Ctrl+C to stop.")
        try:
            import time
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            print("\nStopped.")
    return 0
