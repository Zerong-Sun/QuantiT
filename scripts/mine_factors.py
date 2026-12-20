"""Run the frozen mining experiment on the existing research cache."""
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from quantit.research.factor_mining import build
from scripts.prepare_factor_lab import ROOT


def main():
    report = build(ROOT)
    output = ROOT/"results"
    output.mkdir(exist_ok=True)
    payload = json.dumps(report, ensure_ascii=False, allow_nan=False)
    with NamedTemporaryFile("w", dir=output, delete=False, encoding="utf-8") as tmp:
        tmp.write(payload)
    Path(tmp.name).replace(output/"mining.json")
    print(report["coverage"])


if __name__ == "__main__":
    main()
