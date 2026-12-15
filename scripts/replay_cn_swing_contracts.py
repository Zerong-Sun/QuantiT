"""Replay the recorded hybrid and capital-budget follow-up contracts."""
import json
import pandas as pd
from scripts.research_cn_swing import ROOT, CASES, run_one


def main():
    CASES["range_example_25"]=(True,{"max_name_weight":.25,"max_sector_weight":.50,"max_gross":.90})
    for label in ("hybrid","size"):
        contract=json.loads((ROOT/f"{label}-followup-contract.json").read_text())
        results=[run_one(*job) for job in contract["jobs"]]
        pd.DataFrame(results).to_csv(ROOT/f"{label}-followup.csv",index=False)


if __name__=="__main__":
    main()
