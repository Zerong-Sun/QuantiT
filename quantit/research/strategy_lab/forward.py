"""Advance only closed US sessions, then lodge the next paper target."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta
from functools import cached_property, lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import sqlite3
from tempfile import TemporaryDirectory
import traceback
from zoneinfo import ZoneInfo

import exchange_calendars as calendars
import pandas as pd

from quantit.research import futures_data
from . import macro, paper


def now_local():
    return datetime.now(ZoneInfo("Asia/Shanghai"))


def last_session(calendar, now):
    eastern = now.astimezone(ZoneInfo("America/New_York"))
    date = eastern.date() - timedelta(days=int((eastern.hour, eastern.minute) < (18, 30)))
    return str(calendar.date_to_session(str(date), direction="previous").date())


def next_month(calendar, day):
    first = pd.Timestamp(day) + pd.offsets.MonthBegin()
    return str(calendar.date_to_session(first, direction="next").date())


def pin(root, kind, version):
    """Preserve the scoring inputs separately from replaceable research builds."""
    if not re.fullmatch("[0-9a-f]{16}", version):
        raise ValueError("无效模型版本")
    folder = root / "forward" / "models" / f"{kind}-{version}"
    if not folder.exists():
        folder.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=folder.parent) as tmp:
            stage = Path(tmp)
            if kind == "equity":
                name = "equity-v2.sqlite3"
                shutil.copyfile(root / name, stage / name)
                with closing(sqlite3.connect((stage / name).as_uri()+"?mode=ro", uri=True)) as db:
                    stored = db.execute("SELECT version FROM fits WHERE stage='test'").fetchone()
                    if stored != (version,) or db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                        raise ValueError("股票模型与登记版本不符")
            else:
                name = "futures-v2.json"
                source = root / "archive" / f"futures-v2-{version}.json"
                report = json.loads(source.read_bytes())
                digest = report["fitSha256"]
                if report["version"] != version or not re.fullmatch("[0-9a-f]{64}", digest):
                    raise ValueError("VX 模型与登记版本不符")
                archive = stage / "archive"
                archive.mkdir()
                weights = f"vx-forest-{digest}.json"
                raw = (root / "archive" / weights).read_bytes()
                if sha256(raw).hexdigest() != digest:
                    raise ValueError("VX 权重损坏")
                (archive / weights).write_bytes(raw)
                shutil.copyfile(source, stage / name)
            (stage / "manifest.json").write_text(json.dumps({
                "name": name, "sha256": sha256((stage / name).read_bytes()).hexdigest()}))
            stage.rename(folder)
    return folder


def checked_model(root, kind, version):
    folder = pin(root, kind, version)
    manifest = json.loads((folder / "manifest.json").read_bytes())
    name = "equity-v2.sqlite3" if kind == "equity" else "futures-v2.json"
    if manifest["name"] != name or sha256((folder / name).read_bytes()).hexdigest() != manifest["sha256"]:
        raise ValueError("模拟模型校验失败")
    return folder


class Data:
    def __init__(self, root, through, version):
        self.root = root
        self.through = through
        self.version = version

    @cached_property
    def curve(self):
        # Only the rolling copy may change after the experiment is registered.
        dest = self.root / "forward"
        dest.mkdir(exist_ok=True)
        path = dest / "futures.sqlite3"
        source = path if path.is_file() else self.root / "futures.sqlite3"
        if futures_data.vx_info(source)["end"] < self.through:
            if not (dest / "vx").exists():
                shutil.copytree(self.root / "vx", dest / "vx")
            futures_data.build_vx(path)
            source = path
        frame = futures_data.load_vx(source).loc[:self.through]
        if str(frame.index[-1].date()) != self.through:
            raise ValueError(f"CFE 结算数据尚未覆盖 {self.through}")
        return frame

    def vx_signal(self, meta, day, next_day):
        x = self.curve.loc[:day]
        row = x.iloc[-1]
        if str(row.name.date()) != day:
            raise ValueError("信号日缺少结算价")
        if meta["key"] == "carry":
            carry = row.second / row.settle - 1
            quantity = -int(carry > .02)
            reason = f"次月升水 {carry:.2%}。"
        else:
            from . import vx_v2
            model = checked_model(self.root, "futures", meta["version"])
            signal = vx_v2.predict(x, model, key=meta["key"])
            if signal["version"] != meta["version"] or signal["date"] != day:
                raise ValueError("VX 模型版本或日期不符")
            quantity, reason = signal["position"], signal["reason"]
        expires = (pd.Timestamp(row.contract) - pd.Timestamp(next_day)).days
        contract = row.second_contract if expires <= futures_data.ROLL_DAYS else row.contract
        return [dict(symbol="VX " + contract, quantity=quantity)], reason

    @lru_cache(maxsize=1)
    def weights(self, day):
        from . import paper_equity
        model = checked_model(self.root, "equity", self.version)
        return paper_equity.targets(day, self.version, self.root, model_root=model)

    def close(self, meta, state, day):
        if meta["kind"] == "equity":
            names = sorted({p["symbol"] for p in state["positions"] + state["pending"]})
            quotes = {}
            if names:
                from . import paper_equity
                quotes = paper_equity.bars(day, names, self.root)
            mark, trades = paper.equity_close(state, day, quotes)
            return mark, trades, quotes

        x = self.curve.loc[:day]
        if len(x) < 2:
            raise ValueError("缺少连续两个 CFE 结算日")
        today, prior = x.iloc[-1], x.iloc[-2]
        if str(today.name.date()) != day or str(prior.name.date()) != state["cursor"]:
            raise ValueError("CFE 结算日不连续")
        mark, trades = paper.vx_close(state, day, today, prior.contract)
        return mark, trades, dict(contract=today.contract, prior=prior.contract,
                                  settle=today.settle, exit_settle=today.exit_settle)


def plan(db, meta, state, calendar, data, clock):
    """Never backdate a forecast. The standing roll rule can still run on missed days."""
    if state["pending"] or state["equity"] <= 0:
        return state
    day = state["cursor"]
    following = str(calendar.next_session(day).date())
    stock = meta["kind"] == "equity"
    if stock and following[:7] == day[:7]:
        return state
    # Conservative fixed deadline before both NYSE opening and CFE early settlements.
    cutoff = pd.Timestamp(following, tz="America/New_York") + timedelta(hours=9)
    if clock() < cutoff:
        if stock:
            weights = data.weights(day)[meta["key"]]
            if not weights or min(weights.values()) <= 0 or abs(sum(weights.values())-1) > 1e-8:
                raise ValueError("美股月末信号权重错误")
            pending = [dict(symbol=s, weight=w) for s, w in sorted(weights.items())]
            reason = f"计划等权持有 {len(weights)} 只。"
        else:
            pending, reason = data.vx_signal(meta, day, following)
        recorded = clock()
        if recorded < cutoff:
            target = dict(state, pending=pending, next=following, reason=f" {day} 信号。{reason}")
            return paper.record(db, target, "signal", recorded)
    return state


def advance(db, meta, calendar, through, data, clock):
    state = paper.last(db, meta["id"]) or paper.register(db, meta, clock(), through)
    if state["version"] != meta["version"] or state["cursor"] > through:
        raise ValueError("模拟时间或版本错误")
    while state["cursor"] < through and state["equity"] > 0:
        day = str(calendar.next_session(state["cursor"]).date())
        mark, trades, evidence = data.close(meta, state, day)
        due = meta["kind"] == "futures" or day[:7] != state["cursor"][:7]
        missed = int(due and not state["pending"])
        state = dict(state, **mark, cursor=day, asof=day, pending=[], reason="", next=None,
                     missed=state["missed"] + missed)
        state = paper.record(db, state, "close", clock(), trades, evidence)
    return plan(db, meta, state, calendar, data, clock)


def attach_check(root, books):
    """Only show the separate yearly-refit sensitivity test for matching research inputs."""
    path = root / "annual-check.json"
    if not path.is_file():
        return
    report = json.loads(path.read_bytes())
    for kind in ("equity", "futures"):
        doc = json.loads((root / f"{kind}-v2.json").read_bytes())
        hashes = doc["hashes" if kind == "equity" else "source"]
        if any(hashes[name] != report["sources"][name] for name in ("macro.sqlite3", f"{kind}.sqlite3")):
            continue
        for book in books:
            if book["kind"] != kind or book["version"] != doc["version"]:
                continue
            stats = report[kind]["stats"].get(book["key"])
            if stats:
                book["refit"] = {k: stats[k] for k in ("annual", "drawdown", "base", "stress",
                                                       "start", "end", "years", "trimmed")}


def refresh(root=macro.ROOT, clock=now_local):
    root = Path(root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    warnings, books = [], []
    now = clock()
    with closing(sqlite3.connect(root / "strategy-paper.sqlite3")) as db:
        paper.initialize(db)
        models = list(paper.catalog(db, root, warnings))
        for meta in models:
            if meta["generation"] == 2 and meta["selected"]:
                try:
                    pin(root, meta["kind"], meta["version"])
                except Exception as exc:
                    warnings.append(f'{meta["title"]} 无法冻结模型，{exc}')
        stock_version = next((m["version"] for m in models if m["id"] == "equity-v2-blend"), None)
        markets = {k: calendars.get_calendar(v) for k, v in (("equity", "XNYS"), ("futures", "CFE"))}
        ends = {k: last_session(c, now) for k, c in markets.items()}
        data = Data(root, ends["futures"], stock_version)
        for meta in models:
            calendar = markets[meta["kind"]]
            error = None
            if meta["id"] in paper.WATCH:
                try:
                    advance(db, meta, calendar, ends[meta["kind"]], data, clock)
                except Exception as exc:
                    traceback.print_exc()
                    error = f'{meta["title"]} 更新暂停，{exc}'
                    warnings.append(error)
            book = paper.display(db, meta, error)
            if (meta["kind"] == "equity" and book["created"] and not book["next"]
                    and book["equity"] > 0 and not error):
                planned = next_month(calendar, book["cursor"])
                if clock() >= calendar.session_open(planned) - timedelta(minutes=30):
                    planned = next_month(calendar, planned)
                book["next"] = planned
                end = calendar.previous_session(planned).date()
                book["description"] += f" 等待 {end} 收盘数据，开盘前确定目标。"
            books.append(book)
    try:
        attach_check(root, books)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        warnings.append(f"逐年重训结果暂不可用，{exc}")
    doc = dict(books=books, warnings=warnings, updated=clock().isoformat())
    with TemporaryDirectory(dir=root) as folder:
        tmp = Path(folder) / "strategy-paper.json"
        tmp.write_text(paper._dump(doc), encoding="utf-8")
        tmp.replace(root / tmp.name)
    return doc
