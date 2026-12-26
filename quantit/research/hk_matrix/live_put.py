"""Read exact HKEX sessions for the five-day forward put study. No order writes."""
from datetime import date, datetime, timezone
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

import exchange_calendars as xc
import numpy as np
import pandas as pd
import requests

from .hkex import BASE, FIELDS, FOLDER, _candidates

CACHE = Path(FOLDER) / "forward/inputs/hkex"
COLUMNS = {k: v for k, v in FIELDS.items() if v not in ("delta_pct", "iv_pct", "delisted")}


class MissingSessions(ValueError):
    """A different publication of this month may cover the required sessions."""


def _sessions(day):
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("expected Hong Kong session YYYY-MM-DD")
    cal = xc.get_calendar("XHKG")
    if not cal.is_session(day) or cal.session_close(day) + pd.Timedelta(minutes=30) > pd.Timestamp.now(tz="UTC"):
        raise ValueError(f"not a closed Hong Kong session: {day}")
    recent = cal.sessions_in_range(pd.Timestamp(day) - pd.Timedelta(days=31), day)[-5:]
    if len(recent) != 5:
        raise ValueError("incomplete Hong Kong calendar")
    return recent.append(pd.DatetimeIndex([cal.next_session(day)])).tz_localize(None)


def _read(raw, month, required):
    frame = pd.read_csv(
        BytesIO(raw), compression="zip", encoding="utf-16", sep="\t",
        dtype={"Warrant Code": str, "Underlying": str}, na_values="-",
        usecols=list(COLUMNS), low_memory=False,
    ).rename(columns=COLUMNS)
    # HKEX appends plain-text footnotes, not data rows.
    if (frame.day.isna() & frame.code.str.fullmatch(r"\d{5}", na=False)).any():
        raise ValueError("HKEX record missing trade date")
    frame = frame[frame.day.notna()]
    if frame.empty or not frame.day.str.fullmatch(month + r"-[0-9]{2}").all():
        raise ValueError(f"HKEX file is not for {month} (URLs rotate annually)")
    last = date.fromisoformat(frame.day.max()).isoformat()
    missing = sorted(set(required) - set(frame.day))
    if missing:
        raise MissingSessions(f"HKEX missing trading dates {missing}, archive ends {last}")
    f = frame[frame.day.isin(required)].copy()
    required_fields = ["code", "stock", "listed", "expiry", "direction", "kind", "currency"]
    if (f[required_fields].isna().any().any() or not f.code.str.fullmatch(r"\d{5}").all()
            or f.duplicated(["day", "code"]).any()):
        raise ValueError("incomplete or duplicate HKEX security records")
    listed, expiry = (pd.to_datetime(f[k], format="%Y-%m-%d") for k in ("listed", "expiry"))
    when = pd.to_datetime(f.day)
    if (listed > when).any() or (expiry < when).any():
        raise ValueError("invalid HKEX contract dates")
    money = f[["volume", "turnover"]]
    if not np.isfinite(money).all().all() or (money < 0).any().any():
        raise ValueError("invalid HKEX volume or turnover")
    f["traded"] = (f.volume > 0) & (f.turnover > 0)
    if not f.groupby("day").traded.any().all():
        raise ValueError("HKEX missing all market trades for a trading date")
    f["contract"] = f.code + "/" + f.listed
    domestic = f[(f.currency == "HKD") & (f.kind.str.strip() == "Standard")
                 & (f.direction.str.strip() == "Put") & f.stock.str.fullmatch(r"\d{5}")]
    if domestic.strike_ccy.fillna("").astype(str).str.strip().eq("").any():
        raise ValueError("incomplete HKEX put terms")
    puts = domestic[domestic.strike_ccy == "HKD"].copy()
    # Non-standard off-book records on unrelated calls can legitimately lack a mark.
    if (puts.traded & (~np.isfinite(puts.close) | (puts.close <= 0))).any():
        raise ValueError("HKEX traded put without closing price")
    terms = puts[["strike", "ratio"]]
    if (not np.isfinite(terms).all().all() or (terms <= 0).any().any()
            or puts.issuer.fillna("").astype(str).str.strip().eq("").any()):
        raise ValueError("incomplete HKEX put terms")
    return puts, last, f.groupby("day").size().to_dict()


def _archive(root, month, required):
    """Keep the first usable publication, including when a later file fixes a gap."""
    folder = Path(root) / CACHE / month
    url = BASE + f"DW{month[-2:]}.zip"
    existing = (p for p in folder.glob("*.zip") if p.name[:10] >= max(required))
    for target in sorted(existing, key=lambda p: (p.stat().st_mtime_ns, p.name)):
        raw = target.read_bytes()
        digest = sha256(raw).hexdigest()
        if target.name != f"{target.name[:10]}_{digest}.zip":
            raise ValueError(f"HKEX snapshot digest mismatch for {month}")
        try:
            puts, last, counts = _read(raw, month, required)
        except MissingSessions:
            continue
        if target.name[:10] != last:
            raise ValueError(f"HKEX snapshot date mismatch for {month}")
        break
    else:
        response = requests.get(url, headers={"Cache-Control": "no-cache"}, timeout=90)
        response.raise_for_status()
        raw = response.content
        digest = sha256(raw).hexdigest()
        puts, last, counts = _read(raw, month, required)
        target = folder / f"{last}_{digest}.zip"
        folder.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=folder) as temp:
            temp.write(raw)
            temp.flush()
            os.fsync(temp.fileno())
            try:
                os.link(temp.name, target)
            except FileExistsError:
                if target.read_bytes() != raw:
                    raise ValueError(f"conflicting HKEX archive {month}")
    info = dict(url=url, sha256=digest, archive_end=last, rows=counts,
                received_utc=datetime.fromtimestamp(target.stat().st_mtime, timezone.utc).isoformat())
    return puts, info


def load(root, day, symbols):
    """Select the most active qualifying HKD put for each nominated underlying."""
    if not all(re.fullmatch(r"\d{4}\.HK", s) for s in symbols):
        raise ValueError("expected Hong Kong symbols like 0700.HK")
    sessions = _sessions(day)
    dates = sessions[:-1].strftime("%Y-%m-%d")
    frames, sources = [], []
    for month in dates.str[:7].unique():
        frame, meta = _archive(root, month, dates[dates.str.startswith(month)])
        frames.append(frame)
        sources.append(meta)
    names = {s[:4].zfill(5): s for s in symbols}
    puts = pd.concat(frames, ignore_index=True)
    puts = puts[puts.stock.isin(names)].copy()
    if puts.groupby("contract").stock.nunique().gt(1).any():
        raise ValueError("HKEX put changed underlying")
    puts["i"] = dates.get_indexer(puts.day)
    puts["symbol"] = puts.stock.map(names)
    puts["side"] = -1
    picks = {}
    if not puts.empty:
        chosen = _candidates(puts, sessions).drop_duplicates("symbol")
        for r in chosen.itertuples(index=False):
            picks[r.symbol] = dict(
                contract=r.contract, code=r.code, listed=r.listed, issuer=r.issuer,
                expiry=r.expiry, strike=float(r.strike), ratio=float(r.ratio), dte=int(r.dte),
                close=float(r.close), volume=float(r.volume), turnover=float(r.turnover),
                median5=float(r.median5), qualified=int(r.qualified),
            )
    return dict(day=day, picks=picks, meta=dict(sources=sources, sessions=dates.tolist(),
                entry=sessions[-1].date().isoformat(), side=-1, hold=5))


def settlements(root, day, contracts):
    """Return the exact day's traded closing mark or None for an individual no-fill."""
    _sessions(day)
    for key in contracts:
        if not re.fullmatch(r"\d{5}/\d{4}-\d{2}-\d{2}", key) or date.fromisoformat(key[6:]) > date.fromisoformat(day):
            raise ValueError(f"invalid settlement contract {key}")
    puts, _ = _archive(root, day[:7], [day])
    marks = puts[puts.traded].set_index("contract").close.to_dict()
    return {key: marks.get(key) for key in contracts}
