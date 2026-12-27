"""Advance only the HK-Matrix-F1 observation journal. No trading or backdated signals."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, time, timedelta
import fcntl
import hashlib
import json
import logging
import math
from pathlib import Path
import re
import sqlite3
from statistics import mean

import exchange_calendars as xc

from quantit.research.hk_matrix import shadow
from quantit.research.hk_matrix.shadow import HK, LOCK_SHA, encode, first_session
from quantit.research.session_machine import registration_action

CAL = xc.get_calendar("XHKG")
LOG = logging.getLogger(__name__)


def clock():
    return datetime.now(HK)


def shift(day, n):
    return CAL.session_offset(day, n).date().isoformat()


def cutoff(day):
    return datetime.combine(CAL.next_session(day).date(), time(9), HK)


def latest(now):
    """First eligible run after both exchanges close, including HK half-days."""
    now = now.astimezone(HK)
    d = CAL.date_to_session(now.date().isoformat(), direction="previous")
    ready = max(CAL.session_close(d).astimezone(HK) + timedelta(minutes=30),
                datetime.combine(d.date(), time(15, 30), HK))
    return d.date().isoformat() if now >= ready else shift(d, -1)


def verify_source(root):
    source = (root / shadow.DIR / "20261226.sqlite3").resolve()
    with closing(sqlite3.connect(source.as_uri()+"?mode=ro", uri=True)) as db:
        if db.execute("SELECT version,lock_sha FROM release").fetchall() != [("HK-Matrix-1", LOCK_SHA)]:
            raise ValueError("研究版本或锁定表不符")
        required = {"ic_context:20:5:full", "defense+liquidity+fundamental:20:5:full"}
        if not required.issubset({r[0] for r in db.execute("SELECT model FROM locked")}):
            raise ValueError("未找到两组冻结模型")


def save_signal(db, day, track, details, now):
    entry = shift(day, 1)
    due = shift(entry, 5 if track == "put" else 20)
    with db:
        # A busy writer may hold the file across 09:00. Check after acquisition.
        db.execute("BEGIN IMMEDIATE")
        stamp = now()
        if stamp >= cutoff(day) or latest(stamp) != day:
            raise ValueError("不在登记时段内，禁止追开")
        for item, detail in details.items():
            contract = detail.get("pick", {}).get("contract")
            db.execute("""INSERT INTO samples(track,day,item,captured,entry,due,contract,detail)
                           VALUES(?,?,?,?,?,?,?,?)""",
                       (track, day, item, stamp.isoformat(), entry, due, contract, encode(detail)))
        if now() >= cutoff(day):
            raise ValueError("登记期间已过次日竞价截止，撤销整组")


def register_signals(root, db, day, needed, now, equity, puts, errors, check_source):
    try:
        prior = db.execute("SELECT payload,captured FROM rankings WHERE day=?", (day,)).fetchone()
        if prior:
            snapshot = json.loads(prior[0])
            stamp = datetime.fromisoformat(prior[1])
            if now() < stamp:
                raise ValueError("时钟早于收盘快照")
        else:
            if check_source is not None:
                check_source(root)
            snapshot = equity.load(root, day)
            stamp = now()
        scores = snapshot["scores"]
        if (stamp >= cutoff(day) or latest(stamp) != day or snapshot["day"] != day or len(scores) < 15
                or not all(re.fullmatch(r"\d{4}\.HK", name) for name in scores)
                or not all(_number(v[key]) for v in scores.values() for key in ("rule", "ic"))):
            raise ValueError("收盘快照不完整、时点不符或错过登记期")
        if not prior:
            with db:
                db.execute("INSERT INTO rankings VALUES(?,?,?)", (day, stamp.isoformat(), encode(snapshot)))
        order = {name: sorted(scores, key=lambda s: -scores[s][name]) for name in ("ic", "rule")}
        for name in ("ic", "rule"):
            if name in needed:
                save_signal(db, day, name, {"basket": dict(symbols=order[name][:5], pool=list(scores))}, now)
                needed.remove(name)
    except Exception:
        LOG.exception("Equity collection on %s failed", day)
        for name in needed:
            errors[name] = f"{day} 正股输入未就绪，登记窗口内重试。"
        return
    if "put" in needed:
        try:
            tail = order["rule"][-5:][::-1]
            chosen = puts.load(root, day, tail)
            if chosen["day"] != day or chosen["meta"]["entry"] != shift(day, 1):
                raise ValueError("认沽主档日期不符")
            contracts = [p["contract"] for p in chosen["picks"].values()]
            if (set(chosen["picks"])-set(tail) or len(contracts) != len(set(contracts))
                    or any(not re.fullmatch(r"\d{5}/\d{4}-\d\d-\d\d", c)
                           or datetime.fromisoformat(c[6:]).date().isoformat() > day for c in contracts)):
                raise ValueError("认沽合约身份不符")
            save_signal(db, day, "put", {
                sym: dict(symbols=[sym], pick=chosen["picks"].get(sym, {}), meta=chosen["meta"])
                for sym in tail}, now)
        except Exception:
            LOG.exception("Put collection on %s failed", day)
            errors["put"] = f"{day} 港交所月包未就绪，登记窗口内重试。"


def _number(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)


def net(buy, sell, fee):
    if not (_number(buy) and buy > 0 and _number(sell) and sell > 0):
        raise ValueError("成交价格异常")
    return sell*(1-fee)/(buy*(1+fee))-1


def basket(prices, symbols):
    returns = []
    for symbol in symbols:
        buy, sell = prices[symbol]
        if buy is None:
            returns.append(0.)  # failed entry keeps the allocation in cash
        elif sell is None or sell <= 0:
            raise ValueError("到期无有效报价，待核对")
        else:
            returns.append(net(buy, sell, .0025))
    return mean(returns)


def settle(root, db, through, now, equity, puts, errors):
    """Retry previously registered cohorts only. Absent files never imply a no-fill."""
    pending = db.execute("""SELECT s.* FROM samples s LEFT JOIN outcomes o ON o.sample=s.id
        WHERE o.sample IS NULL AND ((s.track='put' AND contract IS NOT NULL AND entry<=?)
        OR (s.track!='put' AND due<=?)) ORDER BY day,id""", (through, through)).fetchall()
    marks, baskets = {}, {}

    def quote(day, contract):
        if day not in marks:
            keys = {s["contract"] for s in pending if s["contract"] and s["entry"] <= day}
            marks[day] = None
            marks[day] = puts.settlements(root, day, sorted(keys))
        if marks[day] is None:
            raise ValueError("整日归档不可用，暂缓本轮其他结算")
        price = marks[day][contract]  # Absent key is not a confirmed no-fill.
        if price is not None and not (_number(price) and price > 0):
            raise ValueError("认沽成交价无效")
        return price

    for s in pending:
        entry, due, track = s["entry"], s["due"], s["track"]
        try:
            detail = json.loads(s["detail"])
            if track != "put":
                if due not in baskets:
                    baskets[due] = equity.window_prices(root, due, entry, detail["pool"], "open")
                px = baskets[due]
                result = ("settled", due, basket(px, detail["symbols"]), basket(px, detail["pool"]), px)
            else:
                buy = quote(entry, s["contract"])
                if buy is None:
                    result = ("no_entry", None, None, None, {"attempt": entry})
                elif through < due:
                    continue
                else:
                    exit_day = sell = None
                    for offset in range(4):
                        check = shift(due, offset)
                        if check > through:
                            break
                        sell = quote(check, s["contract"])
                        if sell is not None:
                            exit_day = check
                            break
                    if exit_day is None:
                        if through < shift(due, 3):
                            continue
                        result = ("zero_recovery", None, -1., None, dict(buy=buy, last=shift(due, 3)))
                    else:
                        symbol = s["item"]
                        a, b = equity.window_prices(root, exit_day, entry, [symbol], "close")[symbol]
                        if any(x is not None and not (_number(x) and x > 0) for x in (a, b)):
                            raise ValueError("认沽正股对照价无效")
                        ref = None if a is None or b is None else 1-b/a
                        result = ("settled", exit_day, net(buy, sell, .015), ref, dict(buy=buy, sell=sell))
            with db:
                db.execute("INSERT INTO outcomes VALUES(?,?,?,?,?,?,?)",
                           (s["id"], now().isoformat(), *result[:4], encode(result[4])))
        except Exception:
            LOG.exception("Cannot settle %s %s", track, s["day"])
            errors[track] = f"{s['day']} 样本报价暂缺，保留待结算。"


def advance(root, db, now, equity, puts, *, check_source=None):
    registered, first = shadow.registration(db)
    prior = db.execute("SELECT checked,errors,next_session FROM heartbeat").fetchone()
    previous = datetime.fromisoformat(registered)
    if prior:
        previous = max(previous, datetime.fromisoformat(prior[0]))

    def timestamp():
        nonlocal previous
        current = now()
        if current.utcoffset() is None or current < previous:
            raise ValueError("前瞻时钟早于登记时间或上次检查")
        previous = current.astimezone(HK)
        return previous

    stamp = timestamp()
    through = latest(stamp)
    # If all inputs were accounted for, only a new close can change outcomes.
    if prior and not json.loads(prior[1]) and prior[2] > through:
        with db:
            db.execute("UPDATE heartbeat SET checked=?", (stamp.isoformat(),))
        return {}
    errors = {}
    next_day = max(first, shift(through, 1))
    if through >= first:
        known = set(map(tuple, db.execute("SELECT track,day FROM samples UNION SELECT track,day FROM gaps")))
        needed = set()
        with db:
            for i, session in enumerate(CAL.sessions_in_range(first, through)):
                day = session.date().isoformat()
                for name in (shadow.TRACKS if i % 20 == 0 else ["put"]):
                    if (name, day) in known:
                        continue
                    action = registration_action(stamp, cutoff(day), day, through)
                    if action == "gap":
                        db.execute("INSERT INTO gaps VALUES(?,?,?)", (name, day, stamp.isoformat()))
                    elif action == "register":
                        needed.add(name)
        if needed:
            register_signals(root, db, through, needed, timestamp, equity, puts, errors, check_source)
            if errors:
                next_day = through
        settle(root, db, through, timestamp, equity, puts, errors)
    with db:
        db.execute("INSERT OR REPLACE INTO heartbeat VALUES(1,?,?,?)",
                   (previous.isoformat(), next_day, encode(errors)))
    return errors


def run(root, register=False, *, register_only=False):
    from quantit.research.hk_matrix import live_equity, live_put

    path = root / shadow.JOURNAL
    if not register and not path.is_file():
        raise FileNotFoundError("请先显式登记前瞻协议")
    if hashlib.sha256(shadow.PLAN.read_bytes()).hexdigest() != shadow.DIGEST:
        raise ValueError("前瞻协议已变化，请核查版本")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        new = not path.exists()
        if new:
            verify_source(root)
        with closing(sqlite3.connect(path, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA recursive_triggers=ON")
            if new:
                stamp = clock()
                shadow.initialize(db, stamp, first_session(stamp), LOCK_SHA)
            if register_only:
                shadow.registration(db)
                return {}
            return advance(root, db, clock, live_equity, live_put, check_source=verify_source)


def main():
    args = argparse.ArgumentParser(description=__doc__)
    mode = args.add_mutually_exclusive_group()
    mode.add_argument("--register", action="store_true", help="register once; never resets a journal")
    mode.add_argument("--register-only", action="store_true", help="prepare the journal without a network tick")
    options = args.parse_args()
    errors = run(Path.home()/".quantit", options.register or options.register_only,
                 register_only=options.register_only)
    if errors:
        LOG.warning("%s", errors)
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
