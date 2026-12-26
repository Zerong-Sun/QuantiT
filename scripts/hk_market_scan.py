"""Read-only Hong Kong equity and call screen. No paper ledger writes."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import io
import json
import math
import sys

import exchange_calendars as xc
import pandas as pd
import requests

RESEARCH = Path(__file__).resolve().parents[1] / "research"
sys.path[:0] = [str(RESEARCH / "hk-wheel"), str(RESEARCH / "hk-v2")]
import feeds
import lab
import paper
import signals
from study import liquid

DW_URL = "https://www.hkex.com.hk/eng/dwrc/search/dwFullList.csv"
HK = ZoneInfo("Asia/Hong_Kong")


def get(url):
    r = requests.get(url, timeout=15)
    r.raise_for_status()
    return r.content


def universe(book, text, entry):
    eq = book[(book[2] == "Equity") & (book[16] == "HKD")]
    warrants = book[(book[2] == "Derivative Warrants") & (book[16] == "HKD")]
    lots = warrants.set_index(0)[4].str.replace(",", "").astype(int)
    codes = set(eq[0])
    rows = []
    for line in text.splitlines()[2:]:
        v = [x.strip() for x in line.split("\t")]
        if (
            len(v) < 15
            or v[3:5] != ["Call", "Standard"]
            or v[14] != "HKD"
            or v[0] not in lots
        ):
            continue
        expiry = pd.to_datetime(v[6], format="%d-%m-%Y")
        if v[2] in codes and 90 <= (expiry - entry).days <= 183:
            rows.append(
                (
                    v[0],
                    v[2],
                    str(expiry.date()),
                    int(lots[v[0]]),
                    v[8],
                    pd.to_datetime(v[5], format="%d-%m-%Y").strftime("%Y%m%d"),
                )
            )
    return set(eq[0]), pd.DataFrame(
        rows, columns=["code", "stock", "expiry", "lot", "strike", "listed"]
    ).set_index("code")


def quotes(codes, day):
    def batch(tickers):
        url = "https://qt.gtimg.cn/q=" + ",".join("r_hk" + t for t in tickers)
        rows = {}
        try:
            lines = get(url).decode("gb18030").splitlines()
        except (requests.RequestException, UnicodeError):
            return rows
        for line in lines:
            v = line.split("~")
            if len(v) < 38 or v[2] not in tickers or v[30][:10].replace("/", "-") != day:
                continue
            try:
                fields = dict(
                    price=float(v[3]),
                    prev=float(v[4]),
                    volume=float(v[6]),
                    high=float(v[33]),
                    low=float(v[34]),
                    amount=float(v[37]),
                )
            except ValueError:
                continue
            if not all(map(math.isfinite, fields.values())):
                continue
            if fields["volume"] < 0 or fields["amount"] < 0:
                continue
            if fields["volume"] > 0 and not (
                0 < fields["low"] <= fields["price"] <= fields["high"]
            ):
                continue
            rows[v[2]] = dict(name=v[1], time=v[30][11:], **fields)
        return rows

    data = {}
    for size in (65, 25):
        todo = sorted(set(codes) - data.keys())
        with ThreadPoolExecutor(4) as pool:
            for chunk in pool.map(
                batch, [todo[i : i + size] for i in range(0, len(todo), size)]
            ):
                data.update(chunk)
    return data


def check_contract(t, q, lot, dates):
    if (
        q["price"] < 0.08
        or q["price"] * q["volume"] < 500000
        or q["price"] * lot * 1.015 > 9000
    ):
        return False
    raw = json.loads(
        get("https://web.ifzq.gtimg.cn/appstock/app/day/query?code=hk" + t)
    )
    data = raw["data"]["hk" + t]["data"]
    b = {r["date"]: r["data"][-1].split()[1:3] for r in data if r["data"]}
    b[dates[-1]] = (q["price"], q["volume"])
    if not all(d in b for d in dates):
        return None
    f = pd.DataFrame([b[d] for d in dates], columns=["close", "volume"]).astype(float)
    if not all(map(math.isfinite, f.to_numpy().flat)):
        return None
    return bool(liquid(f).iloc[-1])


def history(t, day, prev):
    f = feeds.hourly(t, "6mo")
    f = f[~f.index.duplicated(keep="last")].sort_index()
    now = pd.Timestamp.now(tz=HK).tz_localize(None)
    f = f.loc[:now]
    if f.empty or now - f.index[-1] > pd.Timedelta(minutes=90):
        raise ValueError("stale hourly series")
    d = signals.features(f)
    if len(d) < 61 or list(d.index[-2:]) != [prev, day]:
        raise ValueError("short or stale series")
    r = d.iloc[-1]
    if not math.isfinite(r.move) or not math.isfinite(r.ratio):
        raise ValueError("undefined volatility")
    return d, dict(
        asof=str(f.index[-1].time()),
        turn=int(r.turn),
        move=round(r.move * 100, 3),
        ratio=round(r.ratio, 3),
        aa=int(signals.signals(d, "turn", 0.06, 1.2).iloc[-1]),
    )


def scan():
    cal = xc.get_calendar("XHKG")
    now = datetime.now(HK)
    day = pd.Timestamp(now.date())
    if not cal.is_session(day):
        return {"closed": True}
    prev = cal.previous_session(day).tz_localize(None)
    dates = cal.sessions_in_range(day - pd.Timedelta(days=30), day)[-5:].strftime(
        "%Y%m%d"
    )
    book = pd.read_excel(io.BytesIO(get(feeds.URL)), header=None, dtype=str)
    text = get(DW_URL).decode("utf-16")
    stocks, calls = universe(book, text, cal.next_session(day).tz_localize(None))
    if not stocks or calls.empty:
        raise ValueError("HKEX list unavailable")
    q = quotes(
        stocks
        | set(calls.index)
        | {"HSI", "HSTECH", "18575", "19926", "19482", "20166"},
        str(day.date()),
    )
    active = sorted(
        t
        for t in stocks
        if t in q and q[t]["price"] * q[t]["volume"] >= lab.BASE["min_turnover"]
    )
    print("HKEX", book.iloc[1, 0], text.splitlines()[0], file=sys.stderr)
    print(
        "stocks / quoted / liquid / calls / quoted",
        len(stocks),
        len(stocks & q.keys()),
        len(active),
        len(calls),
        len(set(calls.index) & q.keys()),
        file=sys.stderr,
    )
    hist, factors, issues = {}, {}, {}

    def read(t):
        try:
            hist[t], factors[t] = history(t, day, prev)
        except Exception as exc:
            issues[t] = str(exc)[:80]

    def check(t):
        if calls.at[t, "listed"] > dates[0]:
            return False
        try:
            return check_contract(t, q[t], calls.at[t, "lot"], dates)
        except Exception:
            return None

    with ThreadPoolExecutor(5) as pool:
        valid = sorted(set(calls.index) & q.keys())
        tests = dict(zip(valid, pool.map(check, valid)))
        list(pool.map(read, active))
    result = report(now, day, stocks, calls, q, active, hist, factors, issues, tests)
    result.update(securities_date=book.iloc[1, 0], warrant_list=text.splitlines()[0])
    return result


def report(now, day, stocks, calls, q, active, hist, factors, issues, tests):
    # Keep the broad screen separate from the frozen constituent book.
    try:
        official = json.loads(
            (Path.home() / ".quantit/hk-auto/report.json").read_text()
        )
    except (OSError, ValueError):
        official = {}
    current = official.get("day") == str(day.date()) and official.get("version") == "V2"
    longs = []
    if hist:
        dates = (
            xc.get_calendar("XHKG")
            .sessions_in_range(day - pd.Timedelta(days=150), day)
            .tz_localize(None)[-65:]
        )
        frames = {
            k: pd.DataFrame({t: hist[t][k] for t in sorted(hist)}, index=dates)
            for k in ["open", "close", "high", "low", "volume"]
        }
        for t in hist:
            for field, key in [
                ("close", "price"),
                ("volume", "volume"),
                ("high", "high"),
                ("low", "low"),
            ]:
                frames[field].at[day, t] = q[t][key]
        c = frames["close"]
        # Only the cross-sectional ranking is used. Market gate comes from original V2.
        index = pd.DataFrame({"close": float("nan")}, index=dates)
        panel = lab.Panel(
            (*frames.values(), c.notna(), index),
            pd.read_csv(lab.ROOT / "paper_weights.csv", index_col=0),
        )
        for j, side in panel.orders[paper.CFG.entry, paper.CFG.learn][-1]:
            if side == 1:
                t = panel.codes[j]
                if not math.isfinite(panel.model.iat[-1, j]):
                    issues[t] = "incomplete V2 factors"
                    continue
                longs.append(
                    dict(
                        code=t,
                        name=q[t]["name"],
                        price=q[t]["price"],
                        time=q[t]["time"],
                        score=round(panel.model.iat[-1, j], 3),
                    )
                )
    eligible = {}
    for t, result in tests.items():
        if result:
            k = calls.at[t, "stock"]
            eligible.setdefault(k, []).append(
                dict(code=t, **q[t], **calls.loc[t].to_dict())
            )
    for group in eligible.values():
        group.sort(key=lambda r: (-r["price"] * r["volume"], r["code"]))
    aa = []
    for t in sorted(factors, key=lambda k: (-factors[k]["move"], k)):
        if factors[t]["aa"] == 1:
            aa.append(
                dict(
                    code=t,
                    name=q[t]["name"],
                    **factors[t],
                    contracts=eligible.get(t, []),
                )
            )
    return dict(
        start=str(now),
        end=str(datetime.now(HK)),
        stocks=len(stocks),
        quoted=len(stocks & q.keys()),
        liquid=len(active),
        history=len(hist),
        missing=sorted(stocks - q.keys()),
        failures=issues,
        calls=len(calls),
        calls_quoted=len(tests),
        calls_pass=sum(map(len, eligible.values())),
        calls_unknown=sorted(
            set(calls.index) - tests.keys() | {t for t, x in tests.items() if x is None}
        ),
        original=(
            {
                k: official.get(k)
                for k in ("stamp", "regime", "breadth", "trend", "picks")
            }
            if current
            else None
        ),
        indices={t: q.get(t) for t in ("HSI", "HSTECH")},
        extended_watch=longs,
        aa_underlyings=aa,
        reversals={
            t: dict(name=q[t]["name"], **factors[t])
            for t in factors
            if factors[t]["turn"] == 1
        },
        watches={
            t: q.get(t)
            for t in [
                "01211",
                "02899",
                "00857",
                "00700",
                "18575",
                "19926",
                "19482",
                "20166",
            ]
        },
        contracts=eligible,
        paired_calls=sum(bool(r["contracts"]) for r in aa),
        watch_factors={t: factors.get(t) for t in ["01211", "02899", "00857", "00700"]},
    )


if __name__ == "__main__":
    print(json.dumps(scan(), ensure_ascii=False, indent=2, allow_nan=False))
