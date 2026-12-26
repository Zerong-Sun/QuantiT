"""Event study on exchange archives, separate from opening-price AA accounts."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd
import requests

from .data import END, FOLDER

PLAN = Path(__file__).resolve().parents[3] / "research/hk-matrix/HKEX_PLAN.md"
PLAN_SHA = "307a43841054fc41b6ce2b36457070d6905c5649d89e88418168aad9d24db760"
BASE = "https://www.hkex.com.hk/eng/dwrc/download/"
START = "2026-01-01"
HORIZONS = (1, 3, 5)
COST_BPS = (50, 150, 300)
GRACE = 3
KEY = ["day", "symbol", "side"]
FIELDS = {
    "Warrant Code": "code", "Trade Date": "day", "Underlying": "stock",
    "Trading Currency": "currency", "Strike Currency": "strike_ccy",
    "Warrant Type": "kind", "Call/Put": "direction", "Listing Date": "listed",
    "Maturity Date": "expiry", "Delisting Date**": "delisted", "Issuer": "issuer",
    "Strike": "strike", "Ent. Ratio^": "ratio", "Delta (%)": "delta_pct",
    "Implied Volatility (%)": "iv_pct", "Volume": "volume", "Turnover": "turnover",
    "Day High": "high", "Day Low": "low", "Closing Price": "close",
}


def fetch(root):
    """Download only missing months. HKEX recycles URLs, so reject other years."""
    folder = Path(root) / FOLDER / "hkex"
    folder.mkdir(exist_ok=True, parents=True)
    for m in range(1, 13):
        path = folder / f"DW{m:02}.zip"
        if path.exists():
            continue
        response = requests.get(BASE + path.name, timeout=90)
        response.raise_for_status()
        data = BytesIO(response.content)
        with ZipFile(data) as archive:
            if archive.testzip() is not None:
                raise ValueError(f"damaged HKEX archive {path.name}")
        data.seek(0)
        first = pd.read_csv(data, compression="zip", encoding="utf-16", sep="\t", nrows=1)
        if not first.at[0, "Trade Date"].startswith(f"2026-{m:02}-"):
            raise ValueError(f"restore original 2026 archive {path.name} from backup")
        with path.open("xb") as output:
            output.write(response.content)


def _month(path, month, dates, symbols):
    raw = path.read_bytes()
    f = pd.read_csv(BytesIO(raw), compression="zip", encoding="utf-16", sep="\t",
                    dtype={"Warrant Code": str, "Underlying": str}, na_values="-",
                    usecols=list(FIELDS), low_memory=False).rename(columns=FIELDS)
    # Four textual footnotes follow the quoted TSV, with no trading date.
    f = f[f.day.notna()].copy()
    if f.empty or not f.day.str.startswith(month + "-").all():
        raise ValueError(f"unexpected HKEX month {month}")
    if f.duplicated(["code", "day"]).any() or not f.code.str.fullmatch(r"\d{5}").all():
        raise ValueError(f"invalid HKEX code/day {month}")
    info = dict(month=month, url=BASE + path.name, sha256=sha256(raw).hexdigest(),
                plan_sha256=PLAN_SHA, raw_rows=len(f), archive_end=f.day.max())
    f = f[f.day <= END]
    observed = set(f.day)
    wanted = set(dates[dates.str.startswith(month)])
    if observed - wanted:
        raise ValueError(f"stock calendar omits HKEX sessions {sorted(observed - wanted)}")
    info.update(rows_to_cutoff=len(f), sessions=len(observed),
                missing_days=",".join(sorted(wanted - observed)))
    keep = ((f.currency == "HKD") & (f.strike_ccy == "HKD") & (f.kind.str.strip() == "Standard")
            & f.stock.isin(symbols) & f.direction.str.strip().isin(["Call", "Put"]))
    f = f.loc[keep].copy()
    f["symbol"] = f.stock.map(symbols)
    f["side"] = f.direction.str.strip().map({"Call": 1, "Put": -1})
    if f.listed.isna().any() or (f.listed > f.day).any() or f.expiry.isna().any():
        raise ValueError(f"bad HKEX contract dates {month}")
    f["contract"] = f.code + "/" + f.listed
    f["i"] = dates.get_indexer(f.day)
    f["traded"] = (f.volume > 0) & (f.turnover > 0)
    f["outside"] = f.traded & ((f.close > f.high) | (f.close < f.low))
    info["pool_rows"] = len(f)
    return f.drop(columns=["currency", "strike_ccy", "kind", "stock", "direction"]), info


def _coverage(f, names):
    contracts = f.drop_duplicates("contract")
    reused = contracts.loc[contracts.code.duplicated(keep=False), "code"]
    f = f.assign(retired=f.contract.where(f.delisted <= END), reused=f.code.where(f.code.isin(reused)))
    stats = dict(rows=("code", "size"), contracts=("contract", "nunique"),
                 codes=("code", "nunique"), reused_codes=("reused", "nunique"),
                 delisted=("retired", "nunique"), sessions=("day", "nunique"),
                 traded=("traded", "sum"), outside_hlc=("outside", "sum"),
                 iv_observed=("iv_pct", "count"), delta_observed=("delta_pct", "count"))
    pairs = pd.MultiIndex.from_product([names, [1, -1]], names=["symbol", "side"])
    detail = f.groupby(["symbol", "side"]).agg(**stats).reindex(pairs, fill_value=0)
    total = f.assign(symbol="ALL", side=0).groupby(["symbol", "side"]).agg(**stats)
    return pd.concat([total, detail]).reset_index()


def _candidates(f, calendar):
    f = f.sort_values(["contract", "i"])
    # The ordered, unique contract/day key makes this equivalent to five
    # consecutive exchange sessions, including at a month boundary.
    full = (f.contract == f.contract.shift(4)) & (f.i - f.i.shift(4) == 4)
    median = f.turnover.where(f.traded).rolling(5).median()
    next_day = pd.Series(calendar, index=range(len(calendar))).shift(-1)
    days = (pd.to_datetime(f.expiry) - f.i.map(next_day)).dt.days
    ok = full & (median >= 200_000) & (f.turnover >= 500_000) & (f.close >= .08) & days.between(90, 183)
    out = f.loc[ok].copy()
    out["dte"] = days[ok]
    out["median5"] = median[ok]
    out["qualified"] = out.groupby(KEY).contract.transform("size")
    return out.sort_values(["turnover", "contract"], ascending=[False, True])


def _events(signals, f, close, candidates=None):
    dates = close.index.strftime("%Y-%m-%d")
    if candidates is None:
        candidates = _candidates(f, close.index)
    fields = ["contract", "issuer", "expiry", "strike", "ratio", "close",
              "turnover", "iv_pct", "delta_pct", "median5", "qualified"]
    picks = candidates[KEY + fields].drop_duplicates(KEY)
    selected = signals.merge(picks, on=KEY, how="left", validate="m:1")
    selected["i"] = dates.get_indexer(selected.day)
    if (selected.i < 0).any() or not selected.symbol.isin(close.columns).all():
        raise ValueError("HKEX signal outside stock panel")
    active = f.traded & (f.close > 0) & f.contract.isin(selected.contract.dropna())
    quotes = {(q.contract, q.i): q for q in f.loc[active, ["contract", "i", "close", "outside"]]
              .itertuples(index=False)}
    stock = {s: close[s].to_numpy(float) for s in close}
    rows = []
    for signal in selected.itertuples(index=False):
        entry = signal.i + 1
        buy = quotes.get((signal.contract, entry))
        for h in HORIZONS:
            due = entry + h
            row = dict(model=signal.model, day=signal.day, symbol=signal.symbol, side=signal.side,
                       h=h, contract=signal.contract, issuer=signal.issuer, expiry=signal.expiry,
                       strike=signal.strike, ratio=signal.ratio, qualified=signal.qualified,
                       signal_close=signal.close, turnover=signal.turnover, median5=signal.median5,
                       iv_pct=signal.iv_pct, delta_pct=signal.delta_pct, status="tail",
                       entry_day=None, exit_day=None, delay=None, entry_px=None, exit_px=None,
                       entry_outside=None, exit_outside=None, stock_gross=None,
                       net_50=None, net_150=None, net_300=None)
            rows.append(row)
            if due + GRACE >= len(dates):
                continue
            if pd.isna(signal.contract):
                row["status"] = "no_contract"
                continue
            if buy is None:
                row["status"] = "no_entry"
                continue
            row.update(status="zero_recovery", entry_day=dates[entry], entry_px=buy.close,
                       entry_outside=int(buy.outside), exit_px=0.)
            for j in range(due, due + GRACE + 1):
                sell = quotes.get((signal.contract, j))
                if sell is None:
                    continue
                row.update(status="closed" if j == due else "delayed", exit_day=dates[j],
                           delay=j - due, exit_px=sell.close, exit_outside=int(sell.outside))
                prices = stock[signal.symbol]
                if prices[entry] > 0 and prices[j] > 0:
                    row["stock_gross"] = signal.side * (prices[j] / prices[entry] - 1)
                break
            for bps in COST_BPS:
                fee = bps / 10_000
                row[f"net_{bps}"] = row["exit_px"] * (1 - fee) / (buy.close * (1 + fee)) - 1
    return pd.DataFrame(rows).fillna({"qualified": 0})


def _summaries(events, monthly=False):
    keys = ["model", "side", "h"] + (["month"] if monthly else [])
    f = events.assign(month=events.day.str[:7], eligible=events.status.ne("tail"),
                      no_contract=events.status.eq("no_contract"), no_entry=events.status.eq("no_entry"),
                      delayed=events.status.eq("delayed"), zero=events.status.eq("zero_recovery"),
                      matched_iv=events.iv_pct.where(events.entry_px.notna()))
    base = f.groupby(keys).agg(
        signals=("day", "size"), eligible=("eligible", "sum"), no_contract=("no_contract", "sum"),
        no_entry=("no_entry", "sum"), filled=("entry_px", "count"), delayed=("delayed", "sum"),
        zero_recovery=("zero", "sum"), entry_outside=("entry_outside", "sum"),
        exit_outside=("exit_outside", "sum"), iv_observed=("matched_iv", "count"),
        stock_pairs=("stock_gross", "count"), mean_stock=("stock_gross", "mean"))
    base["coverage"] = base.filled / base.eligible.replace(0, np.nan)
    tables = []
    for bps in COST_BPS:
        net = f[f"net_{bps}"].astype(float)
        costs = f.assign(ret=net, won=(net > 0).where(net.notna()).astype(float),
                         paired=net.where(f.stock_gross.notna())).groupby(keys)
        stats = costs.agg(mean_net=("ret", "mean"), median_net=("ret", "median"),
                          win_rate=("won", "mean"), mean_paired_net=("paired", "mean"))
        stats["without_best"] = (costs.ret.sum() - costs.ret.max()) / (base.filled - 1).where(base.filled > 1)
        tables.append(base.join(stats).assign(cost_bps=bps))
    return pd.concat(tables).reset_index()


def run(root, signals, op, close):
    """Return archive audit and overlapping close-to-close diagnostics, never orders."""
    if sha256(PLAN.read_bytes()).hexdigest() != PLAN_SHA:
        raise ValueError("HKEX_PLAN.md digest changed")
    from . import pricing

    history = close
    close = close.loc[START:END]
    if not (close.index.is_unique and close.index.is_monotonic_increasing and
            close.index[-1] == pd.Timestamp(END) and close.index.equals(op.loc[START:END].index)):
        raise ValueError("HKEX calendar")
    signals = signals.loc[signals.day.between(START, END), ["model"] + KEY]
    if signals.empty or signals.duplicated().any() or not signals.side.isin([-1, 1]).all():
        raise ValueError("HKEX signals")
    symbols = {s.split(".")[0].zfill(5): s for s in close}
    folder = Path(root) / FOLDER / "hkex"
    dates = close.index.strftime("%Y-%m-%d")
    data, sources = zip(*[_month(folder / f"DW{m:02}.zip", f"2026-{m:02}", dates, symbols)
                           for m in range(1, 13)])
    f = pd.concat(data, ignore_index=True)
    if f.empty or f.groupby("contract")[["symbol", "side"]].nunique().gt(1).any().any():
        raise ValueError("empty or ambiguous HKEX contracts")
    candidates = _candidates(f, close.index)
    events = _events(signals, f, close, candidates)
    study = pricing.run(root, f, candidates, history, close.index)
    return dict(hkex_sources=pd.DataFrame(sources), hkex_coverage=_coverage(f, close.columns),
                hkex_events=events, hkex_summary=_summaries(events), hkex_monthly=_summaries(events, True),
                **study)


if __name__ == "__main__":
    fetch(Path.home() / ".quantit")
