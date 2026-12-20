"""Serve frozen research artifacts without training, network access or account writes."""
from __future__ import annotations

import csv
from contextlib import closing
import hashlib
import io
import json
from pathlib import Path
import sqlite3
from typing import Literal

from fastapi import FastAPI, HTTPException, Response

ROOT = Path.home() / ".quantit/strategy-lab"
Market = Literal["equity", "futures"]


def _artifact(name: str, folder: str = "round3") -> Response:
    path = ROOT / folder / "review.sqlite3"
    label = "第三轮" if folder == "round3" else "美股仓位"
    if not path.is_file():
        raise HTTPException(404, f"{label}研究结果尚未发布")
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute("SELECT content, sha256 FROM artifacts WHERE name=?", (name,)).fetchone()
        if not row or hashlib.sha256(row[0]).hexdigest() != row[1]:
            raise ValueError("Checksum mismatch")
        headers = {"Cache-Control": "no-store"}
        if name == "report":
            return Response(row[0], media_type="application/json", headers=headers)
        headers["Content-Disposition"] = f'attachment; filename="{folder.replace("/", "-")}-{name}.csv"'
        return Response(row[0], media_type="text/csv", headers=headers)
    except (sqlite3.Error, TypeError, ValueError) as exc:
        raise HTTPException(503, f"{label}验收快照校验失败") from exc


def attach_strategy_lab(app: FastAPI) -> None:
    @app.get("/api/v1/system-risk")
    def system_risk():
        return _artifact("report", "round5")

    @app.get("/api/v1/system-risk/{table}.csv")
    def system_export(table: Literal["ledger", "weights", "cases", "politics", "macroScores"]):
        return _artifact(table, "round5")

    @app.get("/api/v1/equity-risk")
    def equity_risk():
        return _artifact("report", "round4")

    @app.get("/api/v1/equity-risk/recovery")
    def equity_recovery():
        return _artifact("report", "round4/recovery")

    @app.get("/api/v1/equity-risk/proxy")
    def equity_risk_proxy():
        return _artifact("report", "round4/proxy")

    @app.get("/api/v1/equity-risk/recovery/ledger.csv")
    def equity_recovery_ledger():
        return _artifact("ledger", "round4/recovery")

    @app.get("/api/v1/equity-risk/ledger.csv")
    def equity_risk_ledger():
        return _artifact("ledger", "round4")

    @app.get("/api/v1/round3")
    def round3():
        return _artifact("report")

    @app.get("/api/v1/round3/{market}.csv")
    def round3_ledger(market: Market):
        return _artifact(market)

    @app.get("/api/v1/strategy-paper")
    def strategy_paper():
        path = ROOT / "strategy-paper.json"
        if not path.is_file():
            raise HTTPException(404, "本机尚未生成模拟账本")
        try:
            raw = path.read_bytes()
            doc = json.loads(raw)
            if not (isinstance(doc["books"], list) and isinstance(doc["warnings"], list) and doc["updated"]):
                raise ValueError()
            return Response(raw, media_type="application/json", headers={"Cache-Control": "no-store"})
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise HTTPException(503, "模拟账本不完整，请检查本机更新任务") from exc

    @app.get("/api/v1/strategy-lab/{market}")
    def snapshot(market: Market, format: Literal["json", "csv"] = "json"):
        path = ROOT / (market + "-study.sqlite3")
        if not path.is_file():
            raise HTTPException(404, "本机尚未生成研究快照")
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                db.execute("BEGIN")
                row = db.execute("SELECT body FROM snapshot").fetchone()
                if not row:
                    raise ValueError()
                doc = json.loads(row[0])
                if doc["kind"] != market or doc["winner"] not in doc["models"]:
                    raise ValueError()
                if format == "csv":
                    output = io.StringIO()
                    writer = csv.writer(output)
                    rows = db.execute(f"SELECT * FROM {market}_ledger ORDER BY stage DESC,model,date")
                    writer.writerow([item[0] for item in rows.description])
                    writer.writerows(rows)
                    return Response(output.getvalue(), media_type="text/csv",
                                    headers={"Content-Disposition": f'attachment; filename="{market}-ledger.csv"'})
                return Response(row[0], media_type="application/json", headers={"Cache-Control": "no-store"})
        except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
            raise HTTPException(503, "研究快照损坏或不完整，请重新生成") from exc
