"""Read-only local HK matrix report and prospective observation journal."""
from pathlib import Path
import sqlite3

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse

from quantit.research.hk_matrix.shadow import REPORT, read


def attach_hk_matrix_routes(app: FastAPI, root=None):
    directory = root or Path.home()/".quantit"

    @app.get("/api/v1/hk-matrix/forward")
    def forward():
        try:
            return JSONResponse(read(directory), headers={"Cache-Control": "no-store"})
        except (OSError, ValueError, sqlite3.Error, TypeError, KeyError) as exc:
            raise HTTPException(503, "前瞻登记暂时不可读") from exc

    @app.get("/api/v1/hk-matrix/report")
    def report():
        page = directory / REPORT
        if not page.is_file():
            raise HTTPException(404, "尚未生成离线研究报告")
        return FileResponse(page, media_type="text/html", headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'",
        })
