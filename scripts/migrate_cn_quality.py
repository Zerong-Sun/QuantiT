#!/usr/bin/env python3
"""User-requested CN paper strategy replacement; preserve balances and audit history."""
from __future__ import annotations
import inspect
import json
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from quantit.data.cn_quality import load_panels, data_root, atomic_json
from quantit.data.cn_quality_pool import CANDIDATES
from quantit.research.params import active_params_path, load_active_params, write_active_params
from quantit.strategy.cn_book import CNQualityBookStrategy, VERSION



def migrate_history(root: Path, parameters: dict, stamp: str) -> None:
    """Explicit version boundary; archive the old contract and never replay old days."""
    import fcntl
    from quantit.paper.history import history_contract
    protocol = root / "protocol.json"
    if not protocol.exists():
        return
    with (root / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        old = json.loads(protocol.read_text())
        transitions = list(old.get("strategy_transitions", []))
        if any(x.get("version") == VERSION for x in transitions):
            return
        backup = root / "version-backups" / stamp
        backup.mkdir(parents=True, exist_ok=True)
        for name in ("protocol.json", "parameters.yaml", "report.json", "cn.json"):
            if (root / name).exists():
                shutil.copy2(root / name, backup / name)
        frozen = root / "parameters.yaml"
        payload = dict(load_active_params(frozen))
        payload["strategies"] = {**payload.get("strategies", {}), "cn_quality_book": parameters}
        write_active_params(payload, frozen)
        boundary = {"book": "cn", "version": VERSION, "effective_from": "2026-10-24",
                    "previous": "legacy_quality_momentum", "reason": "Explicit user-requested replacement",
                    "previous_contract": str(backup / "protocol.json"), "prior_ledger_replayed": False}
        transitions.append(boundary)
        atomic_json(root / "strategy-transitions.json", transitions)
        atomic_json(protocol, history_contract(root, old["start"], old["signal_strategies"], frozen))
        # Immediate display annotation, without rewriting any daily trades or equity.
        for name in ("report.json", "cn.json"):
            target = root / name
            if not target.exists():
                continue
            report = json.loads(target.read_text())
            report["strategy_transitions"] = transitions
            records = report.get("strategies", [report])
            for record in records:
                if record.get("id") == "cn":
                    record["strategy_transitions"] = [boundary]
                    record["name"] = "A股质量（含策略版本切换）"
            if name == "report.json":
                report["limitations"] = report.get("limitations", []) + ["2026-10-24之前A股质量账本属于旧动量策略，不能作为新估值修复规则的收益证据"]
            atomic_json(target, report)


def main():
    panels = load_panels()
    if set(panels) != set(CANDIDATES):
        raise SystemExit("Complete quality snapshot required before migration")
    path = active_params_path()
    payload = dict(load_active_params(path))
    existing = payload.get("manual_replacements", {}).get("cn_quality_book", {})
    if existing.get("version") == VERSION:
        print("CN quality value v1 already installed")
        return
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = path.with_name(f"active_params.before-cn-value-{stamp}.yaml")
    if path.exists():
        shutil.copy2(path, backup)
    parameters = {k: p.default for k, p in inspect.signature(CNQualityBookStrategy).parameters.items()
                  if k not in {"panels", "universe"} and p.default is not inspect.Parameter.empty}
    strategies = dict(payload.get("strategies", {}))
    old = strategies.get("cn_quality_book", {})
    strategies["cn_quality_book"] = parameters
    payload["strategies"] = strategies
    payload["cn_primary"] = "cn_quality_book"
    replacements = dict(payload.get("manual_replacements", {}))
    replacements["cn_quality_book"] = {"version": VERSION, "installed_at": stamp,
        "reason": "User requested replacement of the CN quality strategy", "validation": "limited_history_not_validated",
        "previous_parameters": old, "backup": str(backup), "balances_reset": False}
    payload["manual_replacements"] = replacements
    migrate_history(Path.home() / ".quantit/history/2026-07-01", parameters, stamp)
    write_active_params(payload, path)
    atomic_json(data_root() / "activation.json", replacements["cn_quality_book"])
    print(json.dumps(replacements["cn_quality_book"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
