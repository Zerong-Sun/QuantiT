"""Read-only catalog of automatic runners versus scheduled reminder jobs.

Launchd and Codex automation files are optional. The documented schedule lives
in this module so the workbench can explain roles without a Mac session.
This module never writes accounts, never ticks strategies, and never feeds
news into parameters.
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from typing import Any

from quantit.news_policy.store import default_db_path
from quantit.paper.books import AUTO_DESK_BOOK_IDS, PAUSED_STRATEGIES, desk_books, get_book
from quantit.paper.runner import default_auto_books, us_book_auto_enabled
from quantit.research.strategy_lab.paper import WATCH

TIMEZONE = "Asia/Shanghai"

ROLE_AUTO = "automatic"
ROLE_REMINDER = "reminder"
ROLE_MANUAL = "manual"
ROLE_ISOLATED = "isolated"
ROLE_PAUSED = "paused"

RETURN_DESK = "desk_paper"
RETURN_HISTORY = "history_replay"
RETURN_FORWARD = "forward_paper"
RETURN_NONE = "none"

AUTO_JOBS = (
    {
        "id": "com.quantit.paper",
        "name": "交易台主调度",
        "launchd": "com.quantit.paper",
        "writes": "模拟账户评估与成交",
        "entry": "scripts/run_service.py",
        "cadence": "主服务常驻；调度间隔见 runner",
    },
    {
        "id": "com.quantit.history",
        "name": "逐日回放",
        "launchd": "com.quantit.history",
        "writes": "独立历史账本与 report.json",
        "entry": "scripts/run_history_service.py",
        "cadence": "各市场收盘窗口后续跑",
    },
    {
        "id": "com.quantit.hk-auto",
        "name": "港股多空与轮证",
        "launchd": "com.quantit.hk-auto",
        "writes": "hk-auto / hk-wheel 快照与独立模拟账",
        "entry": "scripts/hk_auto.py",
        "cadence": "每 180 秒检查港股时段",
    },
    {
        "id": "com.quantit.us-auto",
        "name": "美股多空",
        "launchd": "com.quantit.us-auto",
        "writes": "us-auto 快照与独立模拟账",
        "entry": "scripts/us_auto.py",
        "cadence": "每 180 秒检查美股时段",
    },
    {
        "id": "com.quantit.strategy-paper",
        "name": "策略模拟前瞻账",
        "launchd": "com.quantit.strategy-paper",
        "writes": "strategy-paper 前瞻账本",
        "entry": "scripts/strategy_paper.py",
        "cadence": "每 30 分钟检查开户版本和可执行窗口",
    },
)

# Codex reminder jobs previously lived outside the repo. Times are Asia/Shanghai.
# They are documented here so cloud or fresh clones can still show the schedule.
REMINDER_JOBS = (
    {
        "id": "focus-monthly",
        "name": "月度重点跟踪",
        "times": ("周一 09:30", "周四 09:30"),
        "weekdays": "周一、周四",
        "related": ("mine_frozen_us", "mine_frozen_hk", "master_hk"),
        "purpose": "只读核对月度影子目标与登记进度，生成提醒报告。",
    },
    {
        "id": "hk-open",
        "name": "港股开盘提醒",
        "times": ("交易日 09:35",),
        "weekdays": "港股交易日",
        "related": ("hk", "hk_theme", "hk-auto"),
        "purpose": "开盘后汇总港股账户与独立多空快照，不改账户。",
    },
    {
        "id": "hk-half-preclose",
        "name": "港股半日市收盘前提醒",
        "times": ("半日市 11:45",),
        "weekdays": "港股半日市",
        "related": ("hk", "hk-auto"),
        "purpose": "半日市收盘前只读报告。",
    },
    {
        "id": "hk-midday",
        "name": "港股午间提醒",
        "times": ("交易日 12:05",),
        "weekdays": "港股交易日",
        "related": ("hk", "hk_theme", "hk-auto"),
        "purpose": "午间只读汇总，不写模拟账户。",
    },
    {
        "id": "hk-full-preclose",
        "name": "港股全日市收盘前提醒",
        "times": ("全日市 15:45",),
        "weekdays": "港股全日市",
        "related": ("hk", "hk_theme", "hk-auto"),
        "purpose": "全日市收盘前只读报告。",
    },
    {
        "id": "us-open",
        "name": "美股开盘后提醒",
        "times": ("工作日 22:00", "工作日 23:00"),
        "weekdays": "周一至周五（覆盖夏令/冬令开盘后约 30 分钟）",
        "related": ("us", "us_book", "us-auto"),
        "purpose": "美股开盘后只读报告。两档时间对应夏令与冬令。",
    },
    {
        "id": "us-preclose",
        "name": "美股收盘前提醒",
        "times": ("周二至周六 00:45", "01:45", "03:45", "04:45"),
        "weekdays": "周二至周六（对应美股交易日尾盘，含夏令/冬令）",
        "related": ("us", "us_book", "us-auto"),
        "purpose": "美股收盘前只读报告，不写账户。",
    },
    {
        "id": "special-events",
        "name": "特殊与重大事件汇报",
        "times": ("每日 12:00",),
        "weekdays": "每日，含周末与节假日",
        "cron": "0 12 * * *",
        "related": ("news-policy", "observatory"),
        "purpose": "汇报特殊与重大事件。只读报告，不写账户，不改策略参数。",
    },
)

DESK_CONDITIONS = {
    "us": "质量股票池中的中期趋势延续；负动量时降低风险。适合趋势市，反转时信号滞后。",
    "us_book": "均线顺势与 RSI 超卖修复。默认手动评估，需显式打开自动。",
    "hk": "港股质量组合，由指数动量和波动决定总仓，再按趋势与逆波动分配。",
    "hk_theme": "恒生科技主题轮动，结合供需、政策日历与国际市场评分；弱市降仓。",
    "cn": "A 股经营韧性，区间低位企稳后分批买入；证据不足时禁止新增。",
    "cn_etf": "原行业 ETF 主题轮动已退役，仅保留人工管理。",
}

INDEPENDENT_BOOKS = (
    {
        "id": "hk-auto",
        "name": "港股多空 V2",
        "job": "com.quantit.hk-auto",
        "folder": "hk-auto",
        "currency": "HKD",
        "capital": 1_000_000.0,
        "condition": "恒指趋势和宽度决定多空方向，七因子寻找回调拐点。适合有方向的港股波段，留出检验仍亏损。",
        "page": "hk-auto",
    },
    {
        "id": "hk-wheel",
        "name": "港股轮证 AA",
        "job": "com.quantit.hk-auto",
        "folder": "hk-auto",
        "nested": "wheel",
        "currency": "HKD",
        "capital": 1_000_000.0,
        "condition": "正股小时波动和反转方向筛选认购或认沽。独立观察，九组实验均亏损。",
        "page": "hk-auto",
    },
    {
        "id": "us-auto",
        "name": "美股多空",
        "job": "com.quantit.us-auto",
        "folder": "us-auto",
        "currency": "USD",
        "capital": 1_000_000.0,
        "condition": "SPY 趋势和股票池宽度连续确认后，按中期动量相对波动率排序。小仓位观察。",
        "page": "us-auto",
    },
)

WATCH_CONDITIONS = {
    "equity-v1-momentum": "跳过最近一月，按过去 12 个月涨幅寻找趋势延续。美股月度选股。",
    "equity-v2-blend": "双树得分与跳月动量、高点位置和残差趋势融合。美股月度选股。",
    "equity-v2-defensive": "高波动或加息环境中对融合得分施加下行风险惩罚。对照账。",
    "futures-v1-carry": "次月相对近月升水超过 2% 时尝试赚取期限结构收敛。VX 方向。",
    "futures-v2-risk": "预期收益扣除预计最大不利点差，快速上冲时退出。VX 方向。",
    "futures-v2-forest": "极端随机树估计未来十期空头点差。VX 对照账。",
}

ROLE_NOTES = {
    ROLE_AUTO: "自动任务会写快照或模拟账户，由本机 launchd 或主服务调度。停机、缺数据和风控仍可能阻止成交。",
    ROLE_REMINDER: "提醒任务只读已有账本和快照并生成报告，不写账户、不下单、不改参数。时刻为 Asia/Shanghai。",
    ROLE_MANUAL: "账户仍在交易台，但默认不进入后台自动评估，需要人工或显式打开。",
    ROLE_ISOLATED: "独立研究循环，主调度不执行其委托。",
    ROLE_PAUSED: "策略已停用，保留历史与人工管理。",
}


def quantit_root() -> Path:
    raw = os.environ.get("QUANTIT_HOME", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".quantit"


def history_root(root: Path | None = None) -> Path:
    raw = os.environ.get("QUANTIT_HISTORY_ROOT", "").strip()
    if raw:
        return Path(raw).expanduser()
    return (root or quantit_root()) / "history" / "2026-07-01"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _read_json(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _connect_ro(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=8)
    db.row_factory = sqlite3.Row
    return db


def launchd_status(label: str) -> dict[str, Any]:
    if sys.platform != "darwin":
        return {
            "available": False,
            "state": "unknown",
            "detail": "当前环境不是 macOS，无法读取 launchd。任务是否在跑以本机服务为准。",
        }
    try:
        uid = os.getuid()
        result = subprocess.run(
            ["launchctl", "print", f"gui/{uid}/{label}"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "state": "unknown", "detail": str(exc)[:200]}
    if result.returncode != 0:
        return {
            "available": True,
            "state": "not_loaded",
            "detail": (result.stderr or result.stdout or "launchd 未加载该任务")[:240],
        }
    text = result.stdout or ""
    running = "state = running" in text or "pid =" in text
    return {
        "available": True,
        "state": "running" if running else "loaded",
        "detail": "launchd 已加载" + ("且进程在运行" if running else "，当前未见运行中的 pid"),
    }


def _return_payload(
    *,
    kind: str,
    equity: float | None,
    capital: float | None,
    asof: str | None,
    currency: str | None,
    complete: bool,
    note: str,
    total_return: float | None = None,
) -> dict[str, Any]:
    computed = total_return
    if computed is None and equity is not None and capital not in (None, 0):
        computed = equity / capital - 1
    return {
        "kind": kind,
        "equity": equity,
        "capital": capital,
        "total_return": computed,
        "asof": asof,
        "currency": currency,
        "valuation_complete": complete,
        "note": note,
    }


def read_desk_accounts(root: Path) -> dict[str, dict[str, Any]]:
    path = root / "paper.db"
    books = {book.book_id: book for book in desk_books()}
    empty = {
        book_id: {
            "present": False,
            "cash": None,
            "initial_cash": book.cash,
            "currency": book.currency,
            "positions": 0,
            "recovery_day": None,
            "recovery_equity": None,
            "recovery_status": None,
        }
        for book_id, book in books.items()
    }
    if not path.is_file():
        return empty
    try:
        with closing(_connect_ro(path)) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "accounts" not in tables:
                return empty
            for row in db.execute("SELECT market_id, currency, cash, initial_cash FROM accounts"):
                item = empty.get(row["market_id"])
                if item is None:
                    continue
                item["present"] = True
                item["cash"] = _finite(row["cash"])
                item["initial_cash"] = _finite(row["initial_cash"]) or item["initial_cash"]
                item["currency"] = row["currency"] or item["currency"]
            if "positions" in tables:
                for row in db.execute(
                    "SELECT market_id, COUNT(*) AS n FROM positions WHERE quantity != 0 GROUP BY market_id"
                ):
                    item = empty.get(row["market_id"])
                    if item is not None:
                        item["positions"] = int(row["n"] or 0)
            if "recovery_days" in tables:
                for row in db.execute(
                    "SELECT market_id, day, status, equity FROM recovery_days "
                    "WHERE (market_id, day) IN (SELECT market_id, MAX(day) FROM recovery_days GROUP BY market_id)"
                ):
                    item = empty.get(row["market_id"])
                    if item is not None:
                        item["recovery_day"] = row["day"]
                        item["recovery_status"] = row["status"]
                        item["recovery_equity"] = _finite(row["equity"])
    except sqlite3.Error:
        return empty
    return empty


def read_history(root: Path) -> dict[str, Any]:
    folder = history_root(root)
    report = _read_json(folder / "report.json")
    service = _read_json(folder / "service.json") or {}
    rows = []
    if report:
        for item in report.get("strategies") or []:
            if not isinstance(item, dict) or item.get("archived"):
                continue
            rows.append(
                {
                    "id": item.get("id"),
                    "name": item.get("name"),
                    "equity": _finite(item.get("equity")),
                    "total_return": _finite(item.get("total_return")),
                    "asof": item.get("last_day"),
                    "currency": item.get("currency"),
                    "capital": _finite(item.get("initial_cash")),
                    "status": item.get("status"),
                    "valuation_complete": item.get("status") == "ready" and _finite(item.get("equity")) is not None,
                }
            )
    return {
        "present": report is not None,
        "updated_at": (report or {}).get("updated_at"),
        "service_state": service.get("state"),
        "heartbeat": service.get("heartbeat"),
        "books": rows,
    }


def _snapshot_book(root: Path, spec: dict[str, Any]) -> dict[str, Any]:
    folder = root / spec["folder"]
    report = _read_json(folder / "report.json")
    status = _read_json(folder / "status.json") or {}
    payload = report
    if spec.get("nested") and isinstance(report, dict):
        nested = report.get(spec["nested"])
        payload = nested if isinstance(nested, dict) else None
    equity = _finite((payload or {}).get("equity")) if payload else None
    capital = _finite((payload or {}).get("capital")) if payload else None
    if capital is None:
        capital = spec["capital"]
    asof = None
    if payload:
        asof = payload.get("stamp") or payload.get("day")
    if not asof:
        asof = status.get("stamp")
    complete = equity is not None and not status.get("error")
    note = "独立前瞻模拟账，起点为开户资金。历史回测年化不计入此处。"
    if report is None:
        note = "本机尚未生成该独立模拟快照。"
        complete = False
    elif status.get("error"):
        note = f"调度报告异常：{status.get('error')}"
        complete = False
    elif equity is None:
        note = "快照存在，但缺少可用净值。"
        complete = False
    return {
        "present": report is not None,
        "error": status.get("error"),
        "return": _return_payload(
            kind=RETURN_FORWARD,
            equity=equity,
            capital=capital,
            asof=asof,
            currency=spec["currency"],
            complete=complete,
            note=note,
        ),
    }


def read_strategy_paper(root: Path) -> dict[str, Any]:
    path = root / "strategy-lab" / "strategy-paper.json"
    doc = _read_json(path)
    books = []
    if doc:
        for item in doc.get("books") or []:
            if not isinstance(item, dict) or item.get("id") not in WATCH:
                continue
            capital = _finite(item.get("capital"))
            equity = _finite(item.get("equity"))
            created = item.get("created")
            books.append(
                {
                    "id": item.get("id"),
                    "title": item.get("title") or item.get("id"),
                    "created": created,
                    "asof": item.get("asof") or doc.get("updated"),
                    "equity": equity,
                    "capital": capital,
                    "cash": _finite(item.get("cash")),
                    "status": item.get("status"),
                    "valuation_complete": equity is not None and capital not in (None, 0),
                }
            )
    return {
        "present": doc is not None,
        "updated": (doc or {}).get("updated"),
        "warnings": (doc or {}).get("warnings") or [],
        "books": books,
    }


def read_news_overlay(limit: int = 8) -> dict[str, Any]:
    path = default_db_path()
    empty = {
        "available": False,
        "empty": True,
        "items": [],
        "total": 0,
        "last_refresh_at": None,
        "note": "新闻与政策仅作宏观背景，不进入策略参数、晋级或模拟账户。",
        "empty_reason": "本地新闻政策库尚未建立或为空。",
    }
    if not path.is_file():
        return empty
    try:
        with closing(_connect_ro(path)) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "items" not in tables:
                return empty
            total = db.execute("SELECT COUNT(*) FROM items").fetchone()[0]
            last_refresh = None
            if "meta" in tables:
                row = db.execute("SELECT value FROM meta WHERE key='last_refresh_at'").fetchone()
                last_refresh = row[0] if row else None
            rows = db.execute(
                "SELECT id, title, summary, category, market, source, url, published_at, fetched_at, origin "
                "FROM items ORDER BY COALESCE(published_at, fetched_at) DESC LIMIT 40"
            ).fetchall()
    except sqlite3.Error as exc:
        empty["empty_reason"] = f"新闻政策库无法读取：{exc}"
        return empty
    items = [
        {
            "id": row["id"],
            "title": row["title"],
            "summary": row["summary"],
            "category": row["category"],
            "market": row["market"],
            "source": row["source"],
            "url": row["url"],
            "published_at": row["published_at"],
            "fetched_at": row["fetched_at"],
            "origin": row["origin"],
        }
        for row in rows
    ]
    preferred = [item for item in items if item["category"] in {"policy", "macro"}]
    rest = [item for item in items if item["category"] not in {"policy", "macro"}]
    chosen = (preferred + rest)[:limit]
    return {
        "available": True,
        "empty": total == 0,
        "items": chosen,
        "total": total,
        "last_refresh_at": last_refresh,
        "note": "新闻与政策仅作宏观背景，不进入策略参数、晋级或模拟账户。",
        "empty_reason": None if total else "本地新闻政策库为空。失败时保留旧条目，不会补造新闻。",
    }


def _desk_return(account: dict[str, Any]) -> dict[str, Any]:
    cash = account.get("cash")
    capital = account.get("initial_cash")
    positions = int(account.get("positions") or 0)
    if not account.get("present"):
        return _return_payload(
            kind=RETURN_DESK,
            equity=None,
            capital=capital,
            asof=None,
            currency=account.get("currency"),
            complete=False,
            note="本机尚无交易台账户库。",
        )
    if positions == 0 and cash is not None:
        return _return_payload(
            kind=RETURN_DESK,
            equity=cash,
            capital=capital,
            asof=account.get("recovery_day"),
            currency=account.get("currency"),
            complete=True,
            note="当前无持仓，净值等于现金。收益按交易台开户本金计算，与逐日回放和前瞻账分开。",
        )
    recovery_equity = account.get("recovery_equity")
    if recovery_equity is not None:
        return _return_payload(
            kind=RETURN_DESK,
            equity=recovery_equity,
            capital=capital,
            asof=account.get("recovery_day"),
            currency=account.get("currency"),
            complete=False,
            note="账户仍有持仓。此处列出最近一次历史恢复记录的净值，不是实时盯市；估值不完整。",
        )
    return _return_payload(
        kind=RETURN_DESK,
        equity=None,
        capital=capital,
        asof=None,
        currency=account.get("currency"),
        complete=False,
        note=f"账户有 {positions} 笔持仓，本页不拉取行情，因此不估算实时净值。现金 {cash if cash is not None else '—'}。",
    )


def build_runtime_status(
    root: Path | None = None,
    runner_snapshot: dict[str, Any] | None = None,
    news_limit: int = 8,
) -> dict[str, Any]:
    root = root or quantit_root()
    desk = read_desk_accounts(root)
    history = read_history(root)
    paper = read_strategy_paper(root)
    auto_ids = set((runner_snapshot or {}).get("auto_books") or default_auto_books())
    runner_books = (runner_snapshot or {}).get("books") or {}
    paused = (runner_snapshot or {}).get("paused_strategies") or PAUSED_STRATEGIES

    jobs = []
    for spec in AUTO_JOBS:
        jobs.append({**spec, "role": ROLE_AUTO, "launchd_status": launchd_status(spec["launchd"])})

    strategies: list[dict[str, Any]] = []
    for book in desk_books():
        account = desk[book.book_id]
        if book.book_id in paused:
            role = ROLE_PAUSED
        elif book.book_id in auto_ids:
            role = ROLE_AUTO
        else:
            role = ROLE_MANUAL
        live = runner_books.get(book.book_id) or {}
        strategies.append(
            {
                "id": book.book_id,
                "name": book.label,
                "family": "desk",
                "role": role,
                "job": "com.quantit.paper",
                "market_condition": DESK_CONDITIONS.get(book.book_id, ""),
                "writes_accounts": role == ROLE_AUTO,
                "runner_state": live.get("state"),
                "runner_error": live.get("error"),
                "cash": account.get("cash"),
                "positions": account.get("positions"),
                "return": _desk_return(account),
                "page": "desk",
            }
        )

    history_by_id = {row["id"]: row for row in history["books"] if row.get("id")}
    for book_id, row in history_by_id.items():
        book = get_book(book_id)
        strategies.append(
            {
                "id": f"history:{book_id}",
                "name": (row.get("name") or book_id) + " · 逐日回放",
                "family": "history",
                "role": ROLE_AUTO,
                "job": "com.quantit.history",
                "market_condition": DESK_CONDITIONS.get(book_id, "按上一收盘信号和下一开盘重建的独立回放。"),
                "writes_accounts": True,
                "return": _return_payload(
                    kind=RETURN_HISTORY,
                    equity=row.get("equity"),
                    capital=row.get("capital") or (book.cash if book else None),
                    asof=row.get("asof"),
                    currency=row.get("currency"),
                    complete=bool(row.get("valuation_complete")),
                    note="逐日回放累计收益已计模拟费用，与交易台账户分开，不能相加。",
                    total_return=row.get("total_return"),
                ),
                "page": "history",
            }
        )

    for spec in INDEPENDENT_BOOKS:
        snap = _snapshot_book(root, spec)
        strategies.append(
            {
                "id": spec["id"],
                "name": spec["name"],
                "family": "independent",
                "role": ROLE_AUTO,
                "job": spec["job"],
                "market_condition": spec["condition"],
                "writes_accounts": True,
                "snapshot_present": snap["present"],
                "snapshot_error": snap["error"],
                "return": snap["return"],
                "page": spec["page"],
            }
        )

    paper_by_id = {row["id"]: row for row in paper["books"]}
    for book_id in sorted(WATCH):
        row = paper_by_id.get(book_id) or {}
        present = bool(row)
        complete = bool(row.get("valuation_complete"))
        strategies.append(
            {
                "id": book_id,
                "name": row.get("title") or book_id,
                "family": "strategy-paper",
                "role": ROLE_AUTO,
                "job": "com.quantit.strategy-paper",
                "market_condition": WATCH_CONDITIONS.get(book_id, ""),
                "writes_accounts": True,
                "snapshot_present": paper["present"] and present,
                "return": _return_payload(
                    kind=RETURN_FORWARD,
                    equity=row.get("equity") if present else None,
                    capital=row.get("capital") if present else 100_000.0,
                    asof=row.get("asof") if present else None,
                    currency="USD",
                    complete=complete,
                    note=(
                        "前瞻模拟账，累计收益从开户资金起算。历史复核年化不计入此处。"
                        if present
                        else "本机尚未发布该前瞻账快照。"
                    ),
                ),
                "page": "strategy-paper",
            }
        )

    strategies.append(
        {
            "id": "cl",
            "name": "Closeloop CSI300",
            "family": "closeloop",
            "role": ROLE_ISOLATED,
            "job": None,
            "market_condition": "独立检验沪深 300 Alpha101 因子。模拟样例面板不发委托。",
            "writes_accounts": False,
            "return": _return_payload(
                kind=RETURN_NONE,
                equity=None,
                capital=None,
                asof=None,
                currency="CNY",
                complete=False,
                note="闭环账户与主调度隔离，本页不读取其实验产物作为交易台收益。",
            ),
            "page": "research",
        }
    )

    reminders = []
    for job in REMINDER_JOBS:
        reminders.append(
            {
                **job,
                "role": ROLE_REMINDER,
                "timezone": TIMEZONE,
                "writes_accounts": False,
                "read_only": True,
                "return": _return_payload(
                    kind=RETURN_NONE,
                    equity=None,
                    capital=None,
                    asof=None,
                    currency=None,
                    complete=True,
                    note="提醒任务不维护独立收益账本。请到对应自动账户查看净值。",
                ),
            }
        )

    return {
        "generated_at": _now(),
        "timezone": TIMEZONE,
        "root_present": root.is_dir(),
        "us_book_auto": us_book_auto_enabled(),
        "runner": {
            "connected": runner_snapshot is not None,
            "running": (runner_snapshot or {}).get("running"),
            "last_tick": (runner_snapshot or {}).get("last_tick"),
            "auto_books": sorted(auto_ids),
        },
        "roles": ROLE_NOTES,
        "jobs": jobs,
        "strategies": strategies,
        "reminders": reminders,
        "history": {
            "present": history["present"],
            "updated_at": history["updated_at"],
            "service_state": history["service_state"],
        },
        "strategy_paper": {
            "present": paper["present"],
            "updated": paper["updated"],
            "warnings": paper["warnings"],
        },
        "news": read_news_overlay(news_limit),
        "limitations": [
            "自动任务写快照或模拟账户；提醒任务只读并出报告。",
            "交易台净值、逐日回放、独立多空和策略模拟前瞻账口径不同，不能直接相加。",
            "历史回测年化不是前瞻或交易台收益。",
            "launchd 与 Codex 调度文件缺失时，仍展示仓库内登记的任务说明，本机是否加载标为未知。",
            "新闻与政策只作背景，不改变策略。",
        ],
    }
