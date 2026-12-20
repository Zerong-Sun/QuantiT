"""Isolated USD paper books. Only a previously recorded target can be filled."""
from __future__ import annotations

import json
import math
from pathlib import Path
import sqlite3

from . import equity, vx


def _dump(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _price(value):
    if not math.isfinite(value) or value <= 0:
        raise ValueError("价格或拆股比率无效")
    return float(value)


def _fill(day, symbol, change, price, fee):
    return dict(date=day, symbol=symbol, side="buy" if change > 0 else "sell",
                quantity=abs(change), price=price, fees=fee)


def equity_close(book, day, quotes):
    """Pay ex-date distributions, fill at open, mark at close. Fractional shares."""
    target = {p["symbol"]: p["weight"] for p in book["pending"]}
    old = {p["symbol"]: p["quantity"] for p in book["positions"]}
    names = sorted(set(old) | set(target))
    cash = book["cash"]
    shares, opened, closed = {}, {}, {}
    for name in names:
        bar = quotes[name]
        opened[name], closed[name] = _price(bar["open"]), _price(bar["close"])
        shares[name] = old.get(name, 0.) * _price(bar["split"])
        div = bar["dividend"]
        if not math.isfinite(div) or div < 0:
            raise ValueError(f"{name} 股息异常")
        cash += div * shares[name]
    fills = []
    if target:
        if book["next"] != day or not math.isclose(sum(target.values()), 1.) or min(target.values()) <= 0:
            raise ValueError("目标交易日或权重不符")
        # Solve post-fee NAV so a fully invested target never borrows the fees.
        total = cash + sum(shares[s] * opened[s] for s in names)
        net = total
        for _ in range(8):
            net = total - equity.COST * sum(abs(net * target.get(s, 0.) - shares[s] * opened[s]) for s in names)
        for name in names:
            new = net * target.get(name, 0.) / opened[name]
            delta = new - shares[name]
            if abs(delta * opened[name]) > 1e-8:
                fees = abs(delta * opened[name]) * equity.COST
                fills.append(_fill(day, name, delta, opened[name], fees))
                cash -= delta * opened[name] + fees
                shares[name] = new
        if abs(cash) > 1e-4:
            raise ValueError("调仓后现金对账失败")
        cash = 0.
    held = [dict(symbol=s, quantity=shares[s], price=closed[s]) for s in names if shares[s] > 0]
    value = cash + sum(p["price"] * p["quantity"] for p in held)
    return dict(cash=cash, equity=value, positions=held), fills


def vx_close(book, day, row, prior_contract):
    """Pay variation on yesterday's expiry. A mechanical roll incurs two sides."""
    held = book["positions"]
    old = held[0]["quantity"] if held else 0
    prev = "VX " + prior_contract
    symbol = "VX " + row.contract
    if held and held[0]["symbol"] != prev:
        raise ValueError("持仓与前一结算日合约不符")
    target = book["pending"]
    if target and (book["next"] != day or target[0]["symbol"] != symbol):
        raise ValueError("预定合约或结算日不符")
    new = target[0]["quantity"] if target else old
    if new not in (-1, 0):
        raise ValueError("只允许一张空单或空仓")
    price, exit_price = _price(row.settle), _price(row.exit_settle)
    cash = book["cash"]
    if old:
        cash += old * (exit_price - held[0]["price"]) * vx.MULTIPLIER
    fills = []
    if prev != symbol and old:
        fills.append(_fill(day, prev, -old, exit_price, vx.COST))
        old = 0
    if new != old:
        fills.append(_fill(day, symbol, new-old, price, abs(new-old)*vx.COST))
    cash -= sum(f["fees"] for f in fills)
    positions = [dict(symbol=symbol, quantity=new, price=price)] if new else []
    return dict(cash=cash, equity=cash, positions=positions), fills


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS events(
        book TEXT NOT NULL, session TEXT NOT NULL, event TEXT NOT NULL, recorded_at TEXT NOT NULL,
        state TEXT NOT NULL, fills TEXT NOT NULL, evidence TEXT NOT NULL,
        PRIMARY KEY(book, session, event))""")
    db.execute("CREATE TABLE IF NOT EXISTS studies (name TEXT PRIMARY KEY, body TEXT NOT NULL)")


def last(db, name):
    row = db.execute("SELECT state FROM events WHERE book=? ORDER BY rowid DESC LIMIT 1", (name,)).fetchone()
    return json.loads(row[0]) if row else None


def record(db, state, event, now, fills=(), evidence=None):
    if not math.isfinite(state["equity"]) or not math.isfinite(state["cash"]):
        raise ValueError("权益非有限数值")
    with db:
        db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?)",
                   (state["id"], state["cursor"], event, now.isoformat(), _dump(state),
                    _dump(fills), _dump(evidence)))
    return state


def register(db, meta, now, cursor):
    start = dict(id=meta["id"], version=meta["version"], created=now.isoformat(), cursor=cursor,
                 capital=vx.CAPITAL, cash=vx.CAPITAL, equity=vx.CAPITAL, asof=None,
                 positions=[], pending=[], next=None, reason="", missed=0)
    return record(db, start, "open", now)


def display(db, meta, error=None):
    state = last(db, meta["id"])
    if not state:
        return dict(**meta, status="仅历史复核", created="", asof=None, capital=0, cash=0,
                    equity=0, nav=[], trades=[], positions=[], pending=[], next=None)
    rows = db.execute("""SELECT session, json_extract(state, '$.equity'), fills FROM events
                         WHERE book=? AND event='close' ORDER BY session""", (meta["id"],))
    nav = [dict(date=state["created"][:10], equity=state["capital"])]
    trades = []
    for day, value, fills in rows:
        if nav[-1]["date"] >= day:
            nav.pop()
        nav.append(dict(date=day, equity=value))
        trades.extend(json.loads(fills))
    if error:
        status = "更新暂停"
    elif state["equity"] <= 0:
        status = "本金耗尽"
    elif state["pending"]:
        status = "等待开盘" if meta["kind"] == "equity" else "等待结算"
    else:
        status = "等待月末信号" if meta["kind"] == "equity" else "等待信号"
    description = meta["description"] + state["reason"]
    if state["missed"]:
        description += f' 已错过 {state["missed"]} 次信号，按原仓位估值，不补下单。'
    return {**meta, **state, "description": description, "status": status, "nav": nav, "trades": trades}


V1 = {
    "equity": {
        "momentum": "跳过最近一个月，按过去 12 个月涨幅排名，每月首个交易日开盘等权买入前 20%。",
        "micro": "以个股量价、流动性和风格暴露预测下月相对表现，每月等权持有前 20%。",
        "macro": "将个股特征与滞后的利率、波动和风格数据交互，每月等权持有前 20%。",
    },
    "futures": {
        "carry": "次月升水超过 2% 时，下一结算空一张 VX，否则空仓。",
        "price": "期限结构与量价共同预测未来点差，只在升水和预测同时满足条件时开空。",
        "macro": "将利率、政策和波动率加入量价模型，预测未来五个结算区间的点差。",
    },
}
WATCH = {"equity-v1-momentum", "equity-v2-blend", "equity-v2-defensive",
         "futures-v1-carry", "futures-v2-risk", "futures-v2-forest"}


def _study(root: Path, kind, generation):
    if generation == 1:
        path = root / f"{kind}-study.sqlite3"
        db = sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)
        try:
            doc = json.loads(db.execute("SELECT body FROM snapshot").fetchone()[0])
        finally:
            db.close()
    else:
        doc = json.loads((root / f"{kind}-v2.json").read_bytes())
    if doc["kind"] != kind or doc["winner"] not in doc["models"]:
        raise ValueError("研究快照不匹配")
    rows = []
    for key, m in doc["models"].items():
        if generation == 2 and kind == "equity" and key == "momentum":
            continue  # Same curve and trades already available under v1.
        name = f"{kind}-v{generation}-{key}"
        if generation == 1:
            validation = m["validation"]["annual"]
            description = V1[kind][key]
            benchmark = "同池等权" if kind == "equity" else "零息现金"
            note = "成分覆盖不完整，单边成本 10 基点。" if kind == "equity" else "每张每边 53 美元，未计保证金约束。"
        else:
            validation = m["validation"]
            description, benchmark, note = m["description"], m["benchmark"], m["note"]
        chosen = key == doc["winner"]
        if name in WATCH:
            description = ("验证期入选。" if chosen else "独立对照，未在验证期入选。") + description
        hist = {x: m["metrics"][x] for x in ("annual", "drawdown", "base", "stress")}
        hist.update(series=m["series"], benchmark=benchmark, validation=validation, note=note)
        rows.append(dict(id=name, kind=kind, key=key, title=m["title"], generation=generation,
                         version=doc["version"], history=hist, description=description, selected=chosen))
    return sorted(rows, key=lambda m: (not m["selected"], m["id"] not in WATCH))


def catalog(db, root, warnings):
    """Freeze series at registration, so a study rebuild cannot rewrite a live history."""
    for kind in ("equity", "futures"):
        for generation in (2, 1):
            name = f"{kind}-v{generation}"
            row = db.execute("SELECT body FROM studies WHERE name=?", (name,)).fetchone()
            if not row:
                try:
                    models = _study(root, kind, generation)
                    with db:
                        db.execute("INSERT INTO studies VALUES (?,?)", (name, _dump(models)))
                except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
                    warnings.append(f"{name} 尚未就绪，{exc}")
                    continue
            else:
                models = json.loads(row[0])
            yield from models
