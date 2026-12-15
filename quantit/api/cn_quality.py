"""Read-only evidence for the A-share quality/value book."""
from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pandas as pd

from quantit.data.cn_quality import load_panels, data_root
from quantit.data.cn_quality_pool import CANDIDATES, POOL_VERSION
from quantit.strategy.cn_book import CNQualityBookStrategy, config_params
from quantit.research.params import strategy_params

_DURABLE_LOCK=threading.Lock()
_DURABLE_CACHE={}
_POOL_EXECUTOR=ThreadPoolExecutor(max_workers=1,thread_name_prefix="cn-pool-preview")


def snapshot() -> dict:
    if strategy_params("cn_quality_book").get("strategy_mode")=="durable_range_v2":
        return durable_snapshot()
    panels = load_panels()
    now = pd.Timestamp.now(tz="Asia/Shanghai")
    cutoff = now.tz_localize(None).normalize() - pd.Timedelta(days=int(now.hour < 15))
    strategy = CNQualityBookStrategy(**config_params(strategy_params("cn_quality_book")))
    _, _, diagnostics = strategy.evaluate(panels, cutoff, {})
    rows = []
    for symbol, meta in CANDIDATES.items():
        frame = panels.get(symbol)
        if frame is not None:
            frame = frame.loc[:cutoff]
        last = frame.iloc[-1] if frame is not None and not frame.empty else None
        rows.append({"symbol": symbol, **meta, **diagnostics.get(symbol, {}),
            "price_date": str(frame.index[-1].date()) if last is not None else None,
            "report_date": str(last.report_date.date()) if last is not None and pd.notna(last.get("report_date")) else None,
            "quality_reason": str(last.quality_reason) if last is not None else "缺少财务证据"})
    pointer = data_root() / "current.json"
    manifest = json.loads(pointer.read_text()) if pointer.exists() else {}
    return {"version": POOL_VERSION, "asof": str(cutoff.date()), "candidate_count": len(rows),
        "qualified_count": sum(bool(r.get("quality_ok")) and bool(r.get("financial_fresh")) for r in rows),
        "source_snapshot": manifest.get("snapshot"), "rows": rows,
        "limitations": manifest.get("limitations", ["尚无数据快照"]),
        "note": "质量合格不等于当前买点；这里是空仓准入预览，实际执行读取账户持仓与阶段。"}


def durable_snapshot() -> dict:
    from quantit.data.cn_durable import data_root as durable_root
    pointer=durable_root()/"current.json"
    key=(pointer.stat().st_mtime_ns if pointer.exists() else 0,
         json.dumps(strategy_params("cn_quality_book"),sort_keys=True),
         pd.Timestamp.now(tz="Asia/Shanghai").strftime("%Y-%m-%d-%H"))
    # The pool and individual signal cards share one preview. Avoid concurrent
    # requests each loading 172 ten-year panels and starving the terminal.
    with _DURABLE_LOCK:
        if _DURABLE_CACHE.get("key")==key and time.monotonic()-_DURABLE_CACHE.get("time",0)<60:
            return _DURABLE_CACHE["value"]
        value=_durable_snapshot_uncached()
        _DURABLE_CACHE.update(key=key,time=time.monotonic(),value=value)
        return value


def _durable_snapshot_uncached(*, as_of=None) -> dict:
    from quantit.data.cn_durable import load_snapshot, data_root as durable_root
    from quantit.data.cn_durable_pool import DURABLE_CANDIDATES, POOL_VERSION as durable_version
    from quantit.strategy.cn_durable import CNDurableSwingStrategy
    pointer=durable_root()/"current.json"
    manifest=json.loads(pointer.read_text()) if pointer.exists() else {}
    evidence_path=durable_root()/"snapshots"/manifest.get("snapshot", "missing")/"pool.json"
    evidence={r["symbol"]:r for r in json.loads(evidence_path.read_text())} if evidence_path.exists() else {}
    # A snapshot also carries its last complete row. A preview needs no ten-year
    # history, because every rolling feature was already computed in the builder.
    panels={}
    if evidence and all("current_row" in r for r in evidence.values()):
        for symbol,r in evidence.items():
            f=pd.DataFrame([r["current_row"]],index=[pd.Timestamp(r["price_date"])])
            f["report_date"]=pd.to_datetime(f.report_date)
            panels[symbol]=f
    else:
        panels,manifest=load_snapshot()
    now=pd.Timestamp.now(tz="Asia/Shanghai") if as_of is None else as_of.tz_convert("Asia/Shanghai")
    cutoff=now.tz_localize(None).normalize()-pd.Timedelta(days=int(now.hour<15))
    strategy=CNDurableSwingStrategy(**strategy_params("cn_quality_book"))
    strategy.set_execution_context({"equity":1_000_000.,"positions":{}})
    _,_,diagnostics=strategy.evaluate(panels,cutoff,{})
    rows=[]
    for symbol,meta in DURABLE_CANDIDATES.items():
        frame=panels.get(symbol)
        frame=frame.loc[:cutoff] if frame is not None else None
        last=frame.iloc[-1] if frame is not None and not frame.empty else None
        public_evidence={k:v for k,v in evidence.get(symbol,{}).items() if k!="current_row"}
        rows.append({"symbol":symbol,**meta,**public_evidence,**diagnostics.get(symbol,{}),
            "name":evidence.get(symbol,{}).get("actual_name",meta["name"]),
            "quality_reason":str(last.quality_reason) if last is not None else "证据缺失",
            "price_date":str(frame.index[-1].date()) if last is not None else None,
            "report_date":str(last.report_date.date()) if last is not None and pd.notna(last.get("report_date")) else None})
    return {"version":durable_version,"asof":str(cutoff.date()),"candidate_count":len(rows),
        "qualified_count":sum(bool(r.get("quality_ok")) and bool(r.get("financial_fresh")) for r in rows),
        "source_snapshot":manifest.get("snapshot"),"rows":rows,"limitations":manifest.get("limitations",[]),
        "note":"经营韧性＋披露风险筛选；合格仍需等待低位买点。区间位置依据此前252个交易日；本页为空仓预览，实际交易读取持仓成本与成交阶段。"}


def attach_cn_quality_routes(app):
    @app.get("/api/v1/cn-quality")
    async def cn_quality():
        import asyncio
        # Network-heavy quote endpoints can saturate the shared sync worker pool.
        # This local-file view must remain available independently of those calls.
        return await asyncio.get_running_loop().run_in_executor(_POOL_EXECUTOR,snapshot)
