"""Profile a quantit command with Memray and write summary artifacts."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from quantit.tools.optional import require

BLOCKED_FLAGS = {"--promote"}


def build_parser(parser: argparse.ArgumentParser | None = None) -> argparse.ArgumentParser:
    parser = parser or argparse.ArgumentParser(
        description="Profile a quantit command with Memray. Does not promote parameters."
    )
    parser.add_argument("--output-dir", required=True, help="Directory for capture.bin, summary, and flamegraph")
    parser.add_argument(
        "command",
        nargs=argparse.REMAINDER,
        help="quantit arguments after --, for example: -- research --strategy tsmom",
    )
    return parser


def normalize_command(raw: list[str]) -> list[str]:
    command = list(raw)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        raise ValueError("Pass a quantit command after --, for example: quantit memray --output-dir /tmp/mem -- backtest")
    if any(flag in BLOCKED_FLAGS for flag in command):
        raise ValueError("Memray profiling refuses --promote and never writes active_params.yaml")
    if command[0] in {"python", sys.executable, "-m"}:
        raise ValueError("Pass quantit subcommands only, not a raw Python interpreter")
    return command


def artifact_paths(output_dir: str | Path) -> dict[str, Path]:
    root = Path(output_dir).expanduser()
    return {
        "dir": root,
        "capture": root / "capture.bin",
        "summary": root / "summary.txt",
        "flamegraph": root / "flamegraph.html",
        "table": root / "table.html",
    }


def profile(command: list[str], output_dir: str | Path, *, runner=None) -> dict[str, Path]:
    """Run ``python -m memray run`` then write summary and flamegraph files."""
    require("memray", "Memray")
    args = normalize_command(command)
    paths = artifact_paths(output_dir)
    paths["dir"].mkdir(parents=True, exist_ok=True)
    execute = runner or subprocess.run
    run = execute(
        [
            sys.executable, "-m", "memray", "run",
            "-o", str(paths["capture"]),
            "-m", "quantit.cli",
            *args,
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if getattr(run, "returncode", 0) not in (0, None):
        stderr = getattr(run, "stderr", "") or getattr(run, "stdout", "")
        raise RuntimeError(f"memray run failed ({run.returncode}): {stderr}".strip())
    summary = execute(
        [sys.executable, "-m", "memray", "summary", str(paths["capture"])],
        check=False,
        capture_output=True,
        text=True,
    )
    paths["summary"].write_text(getattr(summary, "stdout", "") or "", encoding="utf-8")
    execute(
        [sys.executable, "-m", "memray", "flamegraph", "-o", str(paths["flamegraph"]), str(paths["capture"])],
        check=False,
        capture_output=True,
        text=True,
    )
    execute(
        [sys.executable, "-m", "memray", "table", "-o", str(paths["table"]), str(paths["capture"])],
        check=False,
        capture_output=True,
        text=True,
    )
    return paths


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    paths = profile(args.command, args.output_dir)
    print(f"Memray capture: {paths['capture']}")
    print(f"Summary: {paths['summary']}")
    print(f"Flamegraph: {paths['flamegraph']}")
    return 0
