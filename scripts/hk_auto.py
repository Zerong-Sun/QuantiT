"""Local HK paper book. Each run reconstructs from frozen closes, never sends orders."""

import json, sys, fcntl, time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import requests
import exchange_calendars as xc

SEED = Path(__file__).resolve().parents[1] / "research/hk-scan-20261217"
sys.path.insert(0, str(SEED))
import replay as engine

HK = ZoneInfo("Asia/Hong_Kong")
HOME = Path.home() / ".quantit/hk-auto"
CAL = xc.get_calendar("XHKG")


def write(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, allow_nan=False))
    tmp.replace(path)


def schedule(day):
    if not CAL.is_session(day):
        return []
    end = CAL.session_close(day).astimezone(HK)
    slots = ["09:35", "10:35", "11:35", "13:10", "14:10", "15:10"]
    return [s for s in slots if s < end.strftime("%H:%M")] + [
        (end + timedelta(minutes=m)).strftime("%H:%M") for m in (-15, 20)
    ]


def due(now):
    day = now.date().isoformat()
    times = schedule(day)
    ready = [x for x in times if x <= now.strftime("%H:%M")]
    if not ready:
        day = str(
            CAL.date_to_session(
                str(now.date() - timedelta(days=1)), direction="previous"
            ).date()
        )
        times = ready = schedule(day)
    return day, ready[-1], ready[-1] == times[-1]


def live(codes, day, previous, final=False):
    out = {}
    for i in range(0, len(codes), 24):
        url = "https://qt.gtimg.cn/q=" + ",".join("r_hk" + t for t in codes[i : i + 24])
        res = requests.get(url, timeout=10)
        res.raise_for_status()
        for line in res.content.decode("gbk").splitlines():
            v = line.split("~")
            if len(v) < 38 or v[2] not in previous:
                continue
            t = v[2]
            if v[30][:10].replace("/", "-") != day:
                continue
            if t == "HSI":
                observed = datetime.strptime(v[30], "%Y/%m/%d %H:%M:%S").replace(
                    tzinfo=HK
                )
                now = datetime.now(HK)
                if final and observed < CAL.session_close(day):
                    raise ValueError("尚无收市行情")
                if (
                    not final
                    and now - observed > timedelta(minutes=15)
                    and not "12:00" <= now.strftime("%H:%M") < "13:10"
                ):
                    raise ValueError("恒指行情过期，保留上次结果")
            if float(v[6]) <= 0:
                continue
            bar = [day] + [float(v[j]) for j in [5, 3, 33, 34, 6]]
            if min(bar[1:]) <= 0 or not bar[4] <= bar[2] <= bar[3]:
                continue
            # Intraday adjusted reference only. Uses the feed’s ex-dividend reference, including its rounding.
            diff = round(previous[t] - float(v[4]), 5)
            if diff < -0.001 or diff > previous[t] * 0.15:
                raise ValueError(f"{t} 昨收口径不一致")
            if diff > 0.001:
                bar.append({"FHcontent": f"{diff}港元"})
            out[t] = bar
    if set(codes) != set(out):
        raise ValueError(
            "未取得当日有效报价 " + ",".join(sorted(set(codes) - set(out)))
        )
    return out


def closed(codes, days):
    def get(t):
        for count in (120, 160, 250):
            url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=hk{t},day,,,{count},"
            try:
                data = requests.get(url, timeout=10).json()["data"]["hk" + t]["day"]
                if data and data[-1][0] >= days[-1]:
                    break
            except (
                requests.RequestException,
                ValueError,
                KeyError,
                IndexError,
                TypeError,
            ):
                pass
            time.sleep(1)
        else:
            raise ValueError(f"{t} 日线未就绪")
        rows = {x[0]: x for x in data}
        for d in days:
            if d not in rows and t != "HSI" and min(rows) < d < max(rows):
                rows[d] = [d, None, None, None, None, 0]
            if d in rows and rows[d][1] is not None:
                o, c, h, l, v = map(float, rows[d][1:6])
                if not 0 < l <= min(o, c) <= max(o, c) <= h or v <= 0:
                    raise ValueError(f"{d} {t} 收盘数据异常")
        return rows

    with ThreadPoolExecutor(4) as pool:
        history = dict(zip(codes, pool.map(get, codes)))
    for day in days:
        missing = [k for k, v in history.items() if day not in v]
        if missing:
            # Only accept an isolated historical gap bracketed by two real bars.
            # A stale feed or missing index must never settle today's book.
            raise ValueError(day + " 缺少收盘数据 " + ",".join(missing))
        yield day, {k: v[day] for k, v in history.items()}


def quotes_for(day, final):
    raw = json.loads((SEED / "bars.json").read_text())
    codes = list(json.loads((SEED / "marks.json").read_text()))
    for t in codes:
        raw[t] = [x for x in raw[t] if x[0] < "2026-12-17"]
    days = [str(x.date()) for x in CAL.sessions_in_range("2026-12-17", day)]
    frozen = days if final else days[:-1]
    missing = [k for k in frozen if not (HOME / (k + ".json")).exists()]
    today = datetime.now(HK).date().isoformat()
    archived = [k for k in missing if k != today]
    if archived:
        for k, v in closed(codes, archived):
            write(HOME / (k + ".json"), v)
    for k in days:
        path = HOME / (k + ".json")
        if path.exists():
            rows = json.loads(path.read_text())
        else:
            previous = {
                t: float(next(r[2] for r in reversed(raw[t]) if r[2])) for t in codes
            }
            if k in frozen:
                try:
                    rows = live(codes, k, previous, final=True)
                except (ValueError, requests.RequestException):
                    _, rows = next(closed(codes, [k]))
                write(path, rows)
            else:
                rows = live(codes, k, previous)
        for t in codes:
            raw[t].append(rows[t])
    return raw


def book_for(day, final):
    return engine.build_book(quotes_for(day, final))


def forward(day, slot, final, stamp):
    sys.path.insert(0, str(SEED.parent / "hk-v2"))
    import paper
    names = {k: v[-1] for k, v in json.loads((SEED / "marks.json").read_text()).items()}
    data = paper.snapshot(quotes_for(day, final), engine.dividend, names)
    if data["day"] != day:
        raise ValueError("V2 行情日期不一致")
    return dict(**data, slot=slot, final=final, stamp=stamp, slots=schedule(day))


def records(frame):
    return json.loads(frame.to_json(orient="records"))


def report(book, slot, final, stamp):
    cfg = engine.CFG
    nav, trades, holds = engine.simulate(book, cfg)
    day = nav.index[-1]
    frame = book[day]
    names = {k: v[-1] for k, v in json.loads((SEED / "marks.json").read_text()).items()}

    def named(xs):
        for h in xs:
            h["name"] = names[h["code"]]
        return xs

    holdings = named(records(holds))
    exits = set()
    for h in holdings:
        h["reason"] = engine.exit_reason(h, frame.loc[h["code"]], cfg)
        if h["reason"]:
            exits.add(h["code"])
    held = {h["code"] for h in holdings}
    free = cfg["slots"] - len(held) + len(exits)
    picks = named(records(engine.ranked(frame, cfg)))
    for x in picks:
        x["action"] = "持仓中" if x["code"] in held else "候补"
        if free and x["code"] not in held:
            x["action"] = "拟开仓"
            free -= 1
    today = named(records(trades[trades.exit == day]))
    entries = [x for x in holdings if x["entry"] == day]
    return dict(
        day=day,
        slot=slot,
        final=final,
        stamp=stamp,
        slots=schedule(day),
        picks=picks,
        holds=holdings,
        trades=named(records(trades.tail(30).iloc[::-1])),
        entries=entries,
        exits=today,
        equity=nav.equity.iloc[-1],
        daily=nav.equity.diff().iloc[-1],
        capital=cfg["capital"],
        net=nav.net.iloc[-1],
        total=len(frame),
        nav=records(nav.reset_index()),
    )


def tick(now, version="V2"):
    day, slot, final = due(now)
    stamp = now.strftime("%Y-%m-%d %H:%M")
    key = day + "_" + slot.replace(":", "")
    path = HOME / "report.json"
    old = json.loads(path.read_text()) if path.exists() else {}
    if old and old.get("version", "V1") != version:
        archive = HOME / ("archive-" + old.get("version", "V1") + "-" + old["key"] + ".json")
        if not archive.exists():
            write(archive, old)
        old = {}
    if version == "V2":
        key = "V2_" + key
    if old.get("key") == key:
        write(HOME / "status.json", dict(stamp=stamp, error=None))
        return
    try:
        if version == "V2":
            data = forward(day, slot, final, stamp)
        else:
            data = report(book_for(day, final), slot, final, stamp)
        if old.get("day") == day:

            def fills(snapshot):
                return (
                    [(x["code"], x["price"], x["side"]) for x in snapshot["entries"]],
                    [(x["code"], x["exit_price"]) for x in snapshot["exits"]],
                )

            if fills(data) != fills(old):
                raise ValueError("开盘价或成交与已保存记录不一致，暂停更新")
        data["key"] = key
        data["history"] = [x for x in old.get("history", []) if x["day"] == day] + [
            {k: data[k] for k in ["day", "slot", "stamp", "equity", "picks", "final", "regime", "trend", "breadth"] if k in data}
        ]
        write(
            HOME / "history" / (key + ".json"),
            {k: v for k, v in data.items() if k != "history"},
        )
        write(path, data)
        write(HOME / "status.json", dict(stamp=stamp, error=None))
    except Exception as exc:
        write(
            HOME / "status.json",
            dict(stamp=stamp, error=str(exc)[:300] or type(exc).__name__),
        )
        raise


if __name__ == "__main__":
    (HOME / "history").mkdir(parents=True, exist_ok=True)
    with (HOME / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        now = datetime.now(HK)
        try:
            tick(now)
        finally:
            # Failure in one paper sleeve must not prevent the other from scanning.
            sys.path.insert(0, str(SEED.parent / "hk-wheel"))
            import wheel
            wheel.publish(HOME, now, CAL, due)
