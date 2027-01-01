"""Serve the paper terminal UI from web/dist, with a fallback page."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from .strategy_lab import attach_strategy_lab

# Keep the built UI and the install instructions addressable at the same
# paths. Unknown API paths must remain real 404s instead of returning HTML.
PAGES = (
    "overview", "runtime", "portfolio", "history", "coverage",
    "watchlist", "indices", "observatory",
    "desk", "strategy-paper", "hk-auto", "us-auto",
    "factor-lab", "equity-lab", "equity-risk", "system-risk",
    "futures", "round3", "library", "research", "compare", "special-situations",
    "fundamentals",
)

_FALLBACK = """<!doctype html>
<html lang="zh-CN">
  <head>
    <meta charset="utf-8" />
    <title>QuantiT · Paper Terminal</title>
    <style>
      body { font: 15px/1.5 -apple-system, sans-serif; background: #f3efe3; color: #202a20;
             max-width: 40rem; margin: 12vh auto; padding: 0 1.5rem; }
      h1 { font-family: Georgia, serif; }
      code { background: #ddd1b8; padding: 2px 6px; border-radius: 4px; }
      pre { background: #faf6ec; border: 2px solid #202a20; padding: 1rem; border-radius: 8px; overflow: auto;
            box-shadow: 6px 8px 0 rgba(32, 42, 32, 0.18); }
      a { color: #438fd8; }
    </style>
  </head>
  <body>
    <h1>QuantiT Paper Terminal</h1>
    <p>API is running. The UI bundle is missing — build it once, then refresh:</p>
    <pre>cd web
npm install
npm run build</pre>
    <p>Or in another terminal run <code>npm run dev</code> and open
      <a href="http://127.0.0.1:5173">http://127.0.0.1:5173</a>.</p>
    <p>Do not open <code>web/index.html</code> as a file; it needs a server.</p>
  </body>
</html>
"""


def frontend_dist() -> Path | None:
    env = os.environ.get("QUANTIT_WEB_DIST")
    candidates = []
    if env:
        candidates.append(Path(env))
    repo_web = Path(__file__).resolve().parents[2] / "web" / "dist"
    candidates.append(repo_web)
    for path in candidates:
        if (path / "index.html").is_file():
            return path
    return None


def mount_frontend(app: FastAPI) -> None:
    attach_strategy_lab(app)

    def paper_snapshot(book):
        import json
        root = Path.home() / ".quantit" / book
        def read(name):
            path = root / name
            return json.loads(path.read_text()) if path.is_file() else None
        return {"report": read("report.json"), "status": read("status.json")}

    @app.get("/api/v1/hk-auto")
    def hk_auto():
        return paper_snapshot("hk-auto")

    @app.get("/api/v1/us-auto")
    def us_auto():
        return paper_snapshot("us-auto")

    dist = frontend_dist()
    if dist and (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=str(dist / "assets")), name="assets")

    def ui_index() -> Response:
        if dist is None:
            return HTMLResponse(_FALLBACK)
        return FileResponse(dist / "index.html")

    for page in ("", *PAGES):
        app.add_api_route("/" + page, ui_index, methods=["GET"],
                          name="ui_" + (page or "index"), include_in_schema=False)
