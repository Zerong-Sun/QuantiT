"""Memray profiler wrapper: arguments, artifacts, and missing extras."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from quantit.tools import memray_profile
from quantit.tools.optional import INSTALL_HINT, MissingResearchTool


def test_parser_requires_output_dir():
    with pytest.raises(SystemExit):
        memray_profile.build_parser().parse_args([])
    args = memray_profile.build_parser().parse_args(["--output-dir", "out", "--", "backtest", "--symbol", "AAPL"])
    assert args.output_dir == "out"
    assert args.command[-2:] == ["--symbol", "AAPL"]


def test_normalize_command_blocks_promote_and_empty():
    with pytest.raises(ValueError, match="after --"):
        memray_profile.normalize_command([])
    with pytest.raises(ValueError, match="--promote"):
        memray_profile.normalize_command(["research", "--promote"])
    assert memray_profile.normalize_command(["--", "backtest"]) == ["backtest"]


def test_missing_memray_dependency(monkeypatch, tmp_path: Path):
    def boom(module, extra_name=None):
        raise MissingResearchTool(f"Memray is not installed. Install optional research tools with: {INSTALL_HINT}")

    monkeypatch.setattr(memray_profile, "require", boom)
    with pytest.raises(MissingResearchTool, match="research-tools"):
        memray_profile.profile(["backtest"], tmp_path)


def test_profile_writes_artifacts_with_stub_runner(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(memray_profile, "require", lambda module, extra_name=None: object())
    calls = []

    def runner(cmd, check=False, capture_output=True, text=True):
        calls.append(cmd)
        if "summary" in cmd:
            return SimpleNamespace(returncode=0, stdout="peak 1.2 MB\n", stderr="")
        if "-o" in cmd:
            Path(cmd[cmd.index("-o") + 1]).write_text("artifact", encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    paths = memray_profile.profile(["--", "backtest", "--symbol", "AAPL"], tmp_path, runner=runner)
    assert paths["capture"].name == "capture.bin"
    assert paths["summary"].read_text(encoding="utf-8") == "peak 1.2 MB\n"
    assert paths["flamegraph"].is_file()
    assert any(cmd[3:6] == ["run", "-o", str(paths["capture"])] or "run" in cmd for cmd in calls)
    assert all("--promote" not in cmd for cmd in calls)
