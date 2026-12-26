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
import sqlite3
from statistics import mean

import exchange_calendars as xc

from quantit.research.hk_matrix import shadow
from quantit.research.hk_matrix.shadow import HK, encode

CAL = xc.get_calendar("XHKG")
LOG = logging.getLogger(__name__)
LOCK_SHA = "2227092a17a6b1c8d4fa4e2c9861fc4e052a1a2ee48c7712a5938bf4da0e79d1"


def clock():
    return datetime.now(HK)


def shift(day, n):
    return CAL.session_offset(day, n).date().isoformat()


def cutoff(day):
    return datetime.combine(CAL.next_session(day).date(), time(9), HK)


def latest(now):
    """First eligible run after both exchanges close, including HK half-days."""
    d = CAL.date_to_session(now.date().isoformat(), direction="previous")
    ready = max(CAL.session_close(d).astimezone(HK) + timedelta(minutes=30),
                datetime.combine(d.date(), time(15, 30), HK))
    return d.date().isoformat() if now >= ready else shift(d, -1)


def first_session(now):
    d = CAL.date_to_session(now.date().isoformat(), direction="next")
    return d.date().isoformat() if now < CAL.session_close(d) else shift(d, 1)


def verify_source(root):
    source = (root / shadow.DIR / "20261226.sqlite3").resolve()
    with closing(sqlite3.connect(source.as_uri()+"?mode=ro", uri=True)) as db:
        if db.execute("SELECT version,lock_sha FROM release").fetchall() != [("HK-Matrix-1", LOCK_SHA)]:
            raise ValueError("研究版本或锁定表不符")
        required = {"ic_context:20:5:full", "defense+liquidity+fundamental:20:5:full"}
        if not required.issubset({r[0] for r in db.execute("SELECT model FROM locked")}):
            raise ValueError("未找到两组冻结模型")


def save_signal(db, day, track, details, stamp):
    if stamp >= cutoff(day):
        raise ValueError("已过次日竞价截止，不追开")
    entry = shift(day, 1)
    due = shift(entry, 5 if track == "put" else 20)
    with db:
        for item, detail in details.items():
            contract = detail.get("pick", {}).get("contract")
            db.execute("""INSERT INTO samples(track,day,item,captured,entry,due,contract,detail)
                           VALUES(?,?,?,?,?,?,?,?)""",
                       (track, day, item, stamp.isoformat(), entry, due, contract, encode(detail)))


def register_signals(root, db, day, needed, now, equity, puts, errors):
    try:
        prior = db.execute("SELECT payload FROM rankings WHERE day=?", (day,)).fetchone()
        if prior:
            snapshot = json.loads(prior[0])
        else:
            snapshot = equity.load(root, day)
            stamp = now()
            scores = snapshot["scores"]
            if (stamp >= cutoff(day) or snapshot["day"] != day or len(scores) < 15 or
                    not all(math.isfinite(v[key]) for v in scores.values() for key in ("rule", "ic"))):
                raise ValueError("收盘快照不完整、时点不符或错过登记期")
            with db:
                db.execute("INSERT INTO rankings VALUES(?,?,?)", (day, stamp.isoformat(), encode(snapshot)))
        scores = snapshot["scores"]
        order = {name: sorted(scores, key=lambda s: -scores[s][name]) for name in ("ic", "rule")}
        for name in ("ic", "rule"):
            if name in needed:
                save_signal(db, day, name, {"basket": dict(symbols=order[name][:5], pool=list(scores))}, now())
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
            save_signal(db, day, "put", {
                sym: dict(symbols=[sym], pick=chosen["picks"].get(sym, {}), meta=chosen["meta"])
                for sym in tail}, now())
        except Exception:
            LOG.exception("Put collection on %s failed", day)
            errors["put"] = f"{day} 港交所月包未就绪，登记窗口内重试。"


def net(buy, sell, fee):
    if not (0 < buy < math.inf and 0 <= sell < math.inf):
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
        return marks[day][contract]

    for s in pending:
        entry, due, track = s["entry"], s["due"], s["track"]
        detail = json.loads(s["detail"])
        try:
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
                        ref = None
                        try:
                            a, b = equity.window_prices(root, exit_day, entry, [symbol], "close")[symbol]
                            if a and b:
                                ref = 1-b/a
                        except Exception:
                            LOG.exception("Missing benchmark %s on %s", symbol, exit_day)
                        result = ("settled", exit_day, net(buy, sell, .015), ref, dict(buy=buy, sell=sell))
            with db:
                db.execute("INSERT INTO outcomes VALUES(?,?,?,?,?,?,?)",
                           (s["id"], now().isoformat(), *result[:4], encode(result[4])))
        except Exception:
            LOG.exception("Cannot settle %s %s", track, s["day"])
            errors[track] = f"{s['day']} 样本报价暂缺，保留待结算。"


def advance(root, db, now, equity, puts):
    registered, first = shadow.registration(db)
    stamp = now()
    if stamp < datetime.fromisoformat(registered):
        raise ValueError("时钟早于登记时间")
    through = latest(stamp)
    prior = db.execute("SELECT checked,errors FROM heartbeat").fetchone()
    # If all inputs were accounted for, only a new close can change outcomes.
    if prior and not json.loads(prior[1]) and latest(datetime.fromisoformat(prior[0])) == through:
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
                    if stamp >= cutoff(day):
                        db.execute("INSERT INTO gaps VALUES(?,?,?)", (name, day, stamp.isoformat()))
                    elif day == through:
                        needed.add(name)
        if needed:
            register_signals(root, db, through, needed, now, equity, puts, errors)
            if errors:
                next_day = through
        settle(root, db, through, now, equity, puts, errors)
    with db:
        db.execute("INSERT OR REPLACE INTO heartbeat VALUES(1,?,?,?)",
                   (stamp.isoformat(), next_day, encode(errors)))
    return errors


def run(root, register=False):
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
            if new:
                stamp = clock()
                shadow.initialize(db, stamp, first_session(stamp), LOCK_SHA)
            return advance(root, db, clock, live_equity, live_put)


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--register", action="store_true", help="register once; never resets a journal")
    options = args.parse_args()
    errors = run(Path.home()/".quantit", options.register)
    if errors:
        LOG.warning("%s", errors)
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
