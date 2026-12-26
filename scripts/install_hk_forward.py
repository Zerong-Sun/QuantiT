"""Register the isolated HK observation journal and a per-user macOS job."""
from pathlib import Path
import os
import plistlib
import subprocess
import sys

LABEL = "com.quantit.hk-forward"


def config(repo, home, python):
    log = home / ".quantit/research/hk_matrix/forward/collector.log"
    return {
        "Label": LABEL, "WorkingDirectory": str(repo),
        "ProgramArguments": [str(python), "-m", "scripts.hk_forward"],
        "RunAtLoad": True, "StartInterval": 900,
        "StandardOutPath": str(log), "StandardErrorPath": str(log),
        "EnvironmentVariables": {"OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1",
                                 "VECLIB_MAXIMUM_THREADS": "1", "MKL_NUM_THREADS": "1"},
    }


def install():
    repo, home = Path(__file__).resolve().parents[1], Path.home()
    target = home / "Library/LaunchAgents" / (LABEL + ".plist")
    target.parent.mkdir(parents=True, exist_ok=True)
    desired = config(repo, home, sys.executable)
    if target.exists() and plistlib.loads(target.read_bytes()) != desired:
        raise RuntimeError(f"Existing LaunchAgent settings differ: {target}")
    domain = f"gui/{os.getuid()}"
    if subprocess.run(["launchctl", "print", f"{domain}/{LABEL}"], capture_output=True).returncode == 0:
        if not target.exists():
            raise RuntimeError("Unknown running LaunchAgent with this label")
        print("Already installed:", LABEL)
        return
    # RunAtLoad owns the first tick. A temporary feed failure must not prevent
    # reinstallation of the retry job for a previously registered journal.
    subprocess.run([sys.executable, "-m", "scripts.hk_forward", "--register-only"], cwd=repo, check=True)
    if not target.exists():
        with target.open("xb") as f:
            plistlib.dump(desired, f)
    subprocess.run(["launchctl", "bootstrap", domain, str(target)], check=True)
    print("Installed:", LABEL)


if __name__ == "__main__":
    install()
