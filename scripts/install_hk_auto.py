"""Install the HK-only paper scanner as a user LaunchAgent."""

import os
import plistlib
import subprocess
from pathlib import Path
import sys


def install():
    repo = Path(__file__).resolve().parents[1]
    label = "com.quantit.hk-auto"
    home = Path.home() / ".quantit/hk-auto"
    home.mkdir(parents=True, exist_ok=True)
    path = Path.home() / "Library/LaunchAgents" / (label + ".plist")
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [sys.executable, "-c", "import scipy,pandas,requests,exchange_calendars"],
        check=True,
    )
    path.write_bytes(
        plistlib.dumps(
            dict(
                Label=label,
                ProgramArguments=[sys.executable, str(repo / "scripts/hk_auto.py")],
                WorkingDirectory=str(repo),
                RunAtLoad=True,
                StartInterval=180,
                StandardErrorPath=str(home / "scheduler.log"),
                StandardOutPath=str(home / "scheduler.log"),
            )
        )
    )
    domain = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", f"{domain}/{label}"], capture_output=True)
    subprocess.run(["launchctl", "bootstrap", domain, str(path)], check=True)
    print(path)


if __name__ == "__main__":
    install()
