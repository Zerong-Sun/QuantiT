"""Standalone derivative-warrant paper sleeve, no broker integration."""

from concurrent.futures import ThreadPoolExecutor
import json
from math import isfinite
import pandas as pd
import requests
from quantit.research.hk_matrix.call_exit import FLEX, FIXED, WINDOW
from quantit.research.session_machine import observe_flex_position
from feeds import CACHE, SYMS, hourly, daily, roster, URL
from signals import features, signals
from study import liquid

COST = 0.015
START = "2026-12-17"
FLEX_START = "2026-12-28"
CAPITAL = 1000000
HK = "Asia/Hong_Kong"


def _now():
    return pd.Timestamp.now(tz=HK)


def _local(value):
    stamp = pd.Timestamp(value)
    return stamp.tz_convert(HK).tz_localize(None) if stamp.tzinfo else stamp


def write(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False))
    tmp.replace(path)


def _call_policy(pos):
    policy = pos.get("exit_policy")
    if policy is not None and (policy not in (FLEX, FIXED) or pos.get("side") != 1):
        raise ValueError("未知退出规则或合约方向不符")
    return policy


def _traded(bar):
    if not isfinite(bar.volume) or bar.volume < 0:
        raise ValueError("轮证成交量异常，等待行情核对")
    return bar.volume > 0


def _can_sell(pos, day, hold, stop, take):
    if _call_policy(pos):
        # An exit must already have been fixed on a preceding close.
        reason = pos.get("exit_reason")
        signal = pos.get("exit_signal")
        if not reason and not signal and pos["age"] < WINDOW:
            return False
        if reason not in ("stop", "trail", "limit") or not signal or signal == day:
            raise ValueError("认购退出指令缺失或交易时点不符")
        return True
    ret = pos["mark"] / pos["buy"] - 1
    return (pos["age"] >= hold
            or (stop is not None and ret <= -stop)
            or (take is not None and ret >= take))


def _observe(pos, day, final):
    """Only a frozen close can arm an exit. Never revise a pending sell."""
    policy = _call_policy(pos)
    if not policy or not final or pos.get("exit_reason"):
        return pos
    if policy == FLEX:
        close = None if pos["stale"] else pos["mark"]
        pos["peak"], reason = observe_flex_position(pos, close, day)
    else:
        reason = "limit" if pos["age"] >= WINDOW else None
    if reason:
        pos.update(exit_reason=reason, exit_signal=day)
    return pos


def ledger(prev, day, quotes, hold=3, stop=None, take=None, *, cost=COST, final=True):
    if prev.get("day") and prev["day"] >= day:
        raise ValueError("轮证账本交易日没有递进")
    cash = prev.get("cash", CAPITAL)
    holds = []
    trades = prev.get("trades", [])[:]
    for pos in prev.get("holds", []):
        b = quotes[pos["code"]]
        traded = _traded(b)
        exit_now = _can_sell(pos, day, hold, stop, take)
        if prev.get("day") and pos.get("exit_signal") and not (
                pos["entry"] <= pos["exit_signal"] <= prev["day"]):
            raise ValueError("认购退出日期与买卖时点不符")
        if exit_now and traded and isfinite(b.open) and b.open > 0:
            proceeds = pos["qty"] * b.open * (1 - cost)
            cash += proceeds
            trades.append(
                dict(
                    **pos,
                    exit=day,
                    sell=float(b.open),
                    pnl=float(proceeds - pos["paid"]),
                )
            )
        else:
            valid = traded and isfinite(b.close) and b.close > 0
            updated = dict(pos, age=pos["age"] + 1,
                           mark=float(b.close) if valid else pos["mark"], stale=not valid)
            if final and exit_now and pos.get("exit_reason"):
                updated["exit_delay"] = pos.get("exit_delay", 0) + 1
            holds.append(_observe(updated, day, final))
    for pick in prev.get("orders", []):
        b = quotes[pick["code"]]
        if len(holds) >= 2 or not _traded(b) or not isfinite(b.open) or b.open < 0.08:
            continue
        qty = pick["qty"]
        if not isfinite(qty) or qty <= 0 or qty != int(qty):
            raise ValueError("无效轮证份数")
        paid = float(qty * b.open * (1 + cost))
        if paid > min(10000, cash) or qty > b.volume:
            continue
        cash -= paid
        valid = isfinite(b.close) and b.close > 0
        opened = dict(**pick, entry=day, paid=paid, buy=float(b.open), age=1,
                      mark=float(b.close if valid else b.open), stale=not valid)
        holds.append(_observe(opened, day, final))
    return dict(
        holds=holds,
        cash=float(cash),
        equity=float(cash + sum(p["qty"] * p["mark"] for p in holds)),
        trades=trades,
    )


def refresh(t, when, final):
    path = CACHE / f"hourly{t}.csv"
    archive = path
    path = CACHE / f"recent{t}.csv"
    source = path if path.exists() else archive
    old = (
        pd.read_csv(source, index_col=0, parse_dates=True)
        if source.exists()
        else pd.DataFrame()
    )
    new = hourly(t, "1mo" if len(old) > 500 else "2y")
    f = pd.concat([old, new]).sort_index(kind="stable")
    f = f[~f.index.duplicated(keep="last")]
    f = f[f.index <= when]
    if f.empty or f.index[-1].date() != when.date():
        raise ValueError(t + " 小时线未更新")
    if final and f.index[-1].hour < when.hour - 1:
        raise ValueError(t + " 小时线缺尾盘")
    tmp = path.with_suffix(".tmp")
    f.to_csv(tmp)
    tmp.replace(path)
    d = features(f)
    r = d.iloc[-1]
    return dict(
        stock=t,
        move=float(r.move),
        ratio=float(r.ratio),
        side=int(signals(d, "turn", 0.06, 1.2).iloc[-1]),
        trend=bool(r.longtrend),
        turn=int(r.turn),
        asof=str(f.index[-1])[11:16],
    )


def shortlist(stock, side, day, next_day, w, get):
    group = w[
        (w.stock == stock)
        & (w.side == side)
        & ((w.expiry - next_day).dt.days.between(90, 183))
    ]
    choices = []
    with ThreadPoolExecutor(4) as pool:
        history = list(pool.map(get, group.index))
    for (code, r), f in zip(group.iterrows(), history):
        if day not in f.index or not liquid(f).at[day]:
            continue
        b = f.loc[day]
        qty = int(9000 / (b.close * (1 + COST) * r.lot)) * int(r.lot)
        if not qty:
            continue
        choices.append(
            dict(
                code=code,
                stock=stock,
                side=side,
                qty=qty,
                expiry=str(r.expiry.date()),
                grade="AA",
                price=float(b.close),
                amount=float(b.close * b.volume),
            )
        )
    return sorted(choices, key=lambda x: (-x["amount"], x["code"]))[:1]


def _recover(book):
    """Carry the distinction between a missed-session replay and a timely scan."""
    return {
        **book,
        **{key: [dict(p, reconstructed=True) if p.get("exit_policy") == FLEX else p
                 for p in book[key]] for key in ("holds", "orders") if key in book},
    }


def scan(day, slot, final, now, cal, *, rows=None, hold=3, folder=None, start=START, clock=None):
    folder = CACHE if folder is None else folder
    current = pd.Timestamp(day)
    tomorrow = cal.next_session(day).tz_localize(None)
    flexible = day >= FLEX_START and hold == 3
    # Before the first scheduled scan the scheduler can still serve yesterday.
    # Never create a late call after the next session's auction has started.
    cutoff = tomorrow + pd.Timedelta(hours=9)
    late = flexible and _local(now) >= cutoff
    prev = _previous(folder, day, start, cal, hold)
    bars = {}

    def get(code):
        if code not in bars:
            f = daily(code)
            f.index = pd.to_datetime(f.index)
            if f.index.has_duplicates or not f.index.is_monotonic_increasing:
                raise ValueError("轮证日线重复或乱序")
            bars[code] = f.loc[:day]
        return bars[code]

    quotes = {}
    for p in prev.get("holds", []) + prev.get("orders", []):
        quotes[p["code"]] = get(p["code"]).loc[current]
    account = ledger(prev, day, quotes, hold, final=final)
    close = cal.session_close(day).tz_convert("Asia/Hong_Kong").tz_localize(None)
    when = close if final else _local(now)
    if rows is None:
        with ThreadPoolExecutor(4) as pool:
            rows = list(pool.map(lambda t: refresh(t, when, final), SYMS.values()))
    rows.sort(key=lambda r: (-abs(r["side"]), -r["move"]))
    orders = []
    watch = [r for r in rows if r["side"] and not (late and r["side"] == 1)]
    if watch and final:
        res = requests.get(URL, timeout=20)
        res.raise_for_status()
        w = roster(res.content)
        if w.empty:
            raise ValueError("轮证名单缺失")
        # A missing session must not be replaced by an older high-volume day.
        recent = cal.sessions_in_range(cal.session_offset(day, -4), day).tz_localize(None)

        def five_sessions(code):
            return get(code).reindex(recent)

        for r in watch:
            if len(account["holds"]) + len(orders) >= 2:
                break
            if any(p["stock"] == r["stock"] for p in account["holds"]):
                continue
            orders += shortlist(r["stock"], r["side"], current, tomorrow, w, five_sessions)
    # Stamp only new main-sleeve calls. Existing instructions, the one-day
    # control, puts and historical replays retain their original exit rules.
    completed = _local(clock() if clock is not None else now)
    if late or (flexible and completed >= cutoff):
        late = True
        orders = [order for order in orders if order["side"] != 1]
        account = _recover(account)
        account["trades"] = [
            dict(t, reconstructed=True) if t.get("exit_policy") == FLEX and t["exit"] == day else t
            for t in account["trades"]
        ]
    elif flexible:
        for order in orders:
            if order["side"] == 1:
                deadline = cal.session_offset(tomorrow, WINDOW).date().isoformat()
                order.update(exit_policy=FLEX, deadline=deadline)
    return dict(
        **account,
        **({"call_missed": True} if late else {}),
        day=day,
        slot=slot,
        stamp=completed.strftime("%Y-%m-%d %H:%M"),
        final=final,
        rows=rows,
        orders=orders,
    )


def _previous(folder, day, start, cal, hold):
    """Resume at the most recent close, including a surviving half-day snapshot."""
    if day <= start:
        return {}
    missing = []
    for session in reversed(cal.sessions_in_range(start, day)[:-1]):
        key = session.date().isoformat()
        slot = (cal.session_close(session).tz_convert(HK) + pd.Timedelta(minutes=20)).strftime("%H:%M")
        book = _publication(folder, key, slot, True)
        if book is not None:
            break
        missing.append(key)
    else:
        raise ValueError("缺少轮证起始账本")

    # After a missed session replay only outstanding instructions. Never invent an entry signal.
    for key in reversed(missing):
        prices = {p["code"]: daily(p["code"]).loc[key] for p in book["holds"] + book["orders"]}
        book = dict(**ledger(_recover(book), key, prices, hold), orders=[], day=key, missed=True)
        write(folder / (key + ".json"), book)
    return book


def _publication(folder, day, slot, final, build=None):
    """Recover an interrupted pair of files without reselecting a contract."""
    snap = folder / (day + "_" + slot.replace(":", "") + ".json")
    paths = [folder / (day + ".json"), snap] if final else [snap]
    frozen = [json.loads(p.read_bytes()) for p in paths if p.exists()]
    if len(frozen) == 2 and frozen[0] != frozen[1]:
        raise ValueError("轮证收盘账与时段快照不一致，保留原件待核对")
    if not frozen and build is None:
        return None
    data = frozen[0] if frozen else build()
    if (not isinstance(data, dict) or data.get("day") != day
            or not all(isinstance(data.get(k), list) for k in ("orders", "holds", "trades"))
            or not all(isinstance(data.get(k), (int, float)) and isfinite(data[k])
                       for k in ("cash", "equity"))):
        raise ValueError("轮证账本不完整，禁止续写")
    if data.get("missed") and build is None and len(frozen) == 1 and paths[0].exists():
        # A reconstructed close has no contemporaneous signal snapshot.
        if data["orders"]:
            raise ValueError("漏采日不应产生新订单")
        return data
    if (data.get("slot") != slot or data.get("final") is not final
            or not isinstance(data.get("rows"), list) or not data.get("stamp")):
        raise ValueError("轮证快照时点不符，禁止覆盖")
    for path in paths:
        if not path.exists():
            write(path, data)
    return data


def publish(home, now, cal, due):
    day, slot, final = due(now)
    report = home / "report.json"
    base = json.loads(report.read_text())
    if base.get("version") != "V2":
        return
    try:
        data = _publication(CACHE, day, slot, final,
                            lambda: scan(day, slot, final, now, cal, clock=_now))
    except Exception as e:
        data = dict(error=str(e)[:170] or type(e).__name__, day=day, slot=slot)
    if base.get("wheel") != data:
        write(report, dict(base, wheel=data))

    if "rows" in data and day >= "2026-12-18":
        publish_one_day(day, slot, final, now, cal, data["rows"])


def publish_one_day(day, slot, final, now, cal, rows):
    """Reuse the frozen signal snapshot, with separate positions and cash."""
    folder = CACHE / "one_day"
    folder.mkdir(exist_ok=True)
    try:
        _publication(folder, day, slot, final,
                     lambda: scan(day, slot, final, now, cal, rows=list(rows), hold=1,
                                  folder=folder, start="2026-12-18"))
    except Exception as exc:
        write(folder / "last_error.json", dict(day=day, slot=slot, error=str(exc)[:170]))
