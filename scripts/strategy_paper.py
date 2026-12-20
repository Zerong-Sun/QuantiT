"""Advance isolated local paper books and publish the read-only workbench snapshot."""
from __future__ import annotations

import argparse
import fcntl
import os
from pathlib import Path
import plistlib
import subprocess
import sys

from quantit.research.strategy_lab import forward, macro


def install(root):
    label = "com.quantit.strategy-paper"
    repo = Path(__file__).resolve().parents[1]
    plist = Path.home() / "Library/LaunchAgents" / (label + ".plist")
    plist.parent.mkdir(parents=True, exist_ok=True)
    log = str(root / "strategy-paper.log")
    plist.write_bytes(plistlib.dumps(dict(
        Label=label, RunAtLoad=True, StartInterval=1800, WorkingDirectory=str(repo),
        ProgramArguments=[sys.executable, "-m", "scripts.strategy_paper", "--root", str(root)],
        StandardOutPath=log, StandardErrorPath=log,
    )))
    domain = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", f"{domain}/{label}"], capture_output=True)
    subprocess.run(["launchctl", "bootstrap", domain, str(plist)], check=True)
    print(plist)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=macro.ROOT)
    parser.add_argument("--install", action="store_true", help="Install a local macOS paper-only updater")
    args = parser.parse_args()
    root = args.root.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    if args.install:
        return install(root)
    with (root / "strategy-paper.lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("A refresh is running.")
            return
        doc = forward.refresh(root)
        active = sum(bool(m["created"]) for m in doc["books"])
        print(doc["updated"], active, "paper books,", len(doc["books"]), "studies", doc["warnings"])
        if doc["warnings"]:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
