"""Read only precomputed research snapshots, never run training in a request."""

import gzip
import hashlib
import json
from functools import lru_cache
from pathlib import Path

from fastapi import Request, Response

from quantit.paper.books import ARCHIVED_MODELS

# Old generated catalogs on disk must not restore removed strategy candidates.
RETIRED_CANDIDATES = {f"daily_{name}" for name in ARCHIVED_MODELS} | {
    f"{venue}_reversal" for venue in ("us", "hk", "cn", "industry")
}

FILES = (
    "mining",
    "shadow",
    "fundamental",
    "catalog",
    "alpha158",
    "optimizer",
    "model_eval",
    "focus",
)
ROOT = Path.home() / ".quantit/research/factor_lab/results"


def signature(root):
    for key in FILES:
        path = root / (key + ".json")
        try:
            info = path.stat()
            yield path, info.st_mtime_ns, info.st_size
        except FileNotFoundError:
            yield path, None, None


@lru_cache(maxsize=2)
def snapshot(version):
    result = dict(factors=[], strategies=[], projects=[], notes=[])
    focus = None
    for path, modified, _ in version:
        try:
            if modified is None:
                raise FileNotFoundError()
            data = json.loads(path.read_bytes())
            if not isinstance(data, dict):
                raise ValueError()
            if path.stem == "focus":
                items = data.get("items")
                if not isinstance(items, list) or not items or any(
                    not isinstance(item, dict) or not item.get("variants") or not item.get("id")
                    for item in items
                ):
                    raise ValueError()
                json.dumps(data, allow_nan=False)
                focus = data
                continue
            for field in result:
                items = data.get(field, [])
                if not isinstance(items, list):
                    raise ValueError()
                for item in items:
                    if field == "notes":
                        if not isinstance(item, str):
                            raise ValueError()
                    elif (
                        not isinstance(item, dict)
                        or not item.get("id")
                        or not item.get("name")
                    ):
                        raise ValueError()
            json.dumps(data, allow_nan=False)
        except (OSError, ValueError):
            result["notes"].append(f"{path.stem} 快照缺失或无效，请重新生成。")
            continue
        for field in result:
            result[field].extend(data.get(field, []))
    result["strategies"] = [s for s in result["strategies"] if s["id"] not in RETIRED_CANDIDATES]
    if focus is not None:
        result["focus"] = focus
    raw = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()
    return (
        raw,
        gzip.compress(raw, compresslevel=4),
        'W/"' + hashlib.sha256(raw).hexdigest() + '"',
    )


def factor_lab(request: Request):
    raw, compressed, tag = snapshot(tuple(signature(ROOT)))
    headers = {
        "ETag": tag,
        "Cache-Control": "private, no-cache",
        "Vary": "Accept-Encoding",
    }
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers=headers)
    if "gzip" in request.headers.get("accept-encoding", "").lower().split(", "):
        headers["Content-Encoding"] = "gzip"
        raw = compressed
    return Response(raw, media_type="application/json", headers=headers)
