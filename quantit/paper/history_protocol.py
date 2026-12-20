"""Version boundary for the 2026-12-20 retirement. Never rewrite a v1 protocol."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

from quantit.paper.books import ARCHIVED_HISTORIES
from quantit.paper.history_data import atomic_json

# Pairs pin the reviewed source diff. Any unrelated change (including parameters,
# fees, fill semantics, model definitions or another file) still blocks continuation.
_CHANGES = {
    "history.py": (
        '54cb07628a7ee871b976b2b6667e832a58f7bdfe4f61d320433661bfab65cd82',
        "689217d698b3f60947b14549623906e37db21f98b032d24fdc2facbb45b6128e",
    ),
    "runner.py": (
        '5a8c3215a1fcddb1effb79ac10daa8fca8ed59ac64396d93b95ec820b978b0de',
        "2818cee8a944da49ab0640c41c990d4c7be220216616a7354485cef5b88f5a9c",
    ),
    "history_data.py": (
        'bbb2dc9c0857ad12c85fa8f1f4ed3a4665b8b061272d3039b72017baf2a27ce1',
        "cff216fd2b0a796f4a544701a00597141bf185d0fadc308db677aaff87071795",
    ),
    "books.py": (
        None,
        "7ffb200db470373762657fc50bb2c01b3f8ed5bbbef832de2e14db125f512fd2",
    ),
    "catalog.py": (
        '7c583025d28dfb5b7fac11cf440fede6cc0eb4927fc7f1bbd5a2b04f8e49eece',
        "3790b789ddeabe2103181cdf3b6d5014c47fc641eb9ab38557f2935aa7f0bc59",
    ),
    "signals.py": (
        '0123f2d94dcffd035d31521e8de3cd5a9a535838d74473cdd66e308e2c7b8c77',
        "844ef747d436f0ee899f04ffc62cde96e17dd0693f3b37532438663d4c61bbf3",
    ),
}
_ERROR = "Frozen history contract changed; create a separate history instead"


def _retirement_contract(old: dict) -> dict:
    expected = deepcopy(old)
    expected.update(version=2, archived=sorted(ARCHIVED_HISTORIES))
    keys = {
        "history.py": (expected, "engine_sha256"),
        **{name: (expected["execution_sources"], name)
           for name in ("runner.py", "history_data.py", "books.py")},
        **{name: (expected["rule_source"], str(Path(__file__).parents[1] / "strategy" / name))
           for name in ("catalog.py", "signals.py")},
    }
    for name, (source, key) in keys.items():
        before, after = _CHANGES[name]
        if source.get(key) != before:
            raise ValueError(_ERROR)
        source[key] = after
    return expected


def freeze_protocol(root: Path, current: dict) -> None:
    """Called under the history lock. Fresh roots need just one protocol."""
    path = root / "protocol.json"
    sidecar = root / "protocol-v2.json"
    if path.exists():
        frozen = json.loads(path.read_text())
        if frozen.get("version") == 1:
            if _retirement_contract(frozen) != current:
                raise ValueError(_ERROR)
            path = sidecar
        elif sidecar.exists():
            raise ValueError(_ERROR)
    elif sidecar.exists():
        raise ValueError(_ERROR)
    if path.exists():
        if json.loads(path.read_text()) != current:
            raise ValueError(_ERROR)
    else:
        atomic_json(path, current)
