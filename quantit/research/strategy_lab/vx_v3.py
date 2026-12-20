"""VX option signals. Frozen annual folds, independent selection and settlement audit."""
from __future__ import annotations

import argparse
from contextlib import closing
from hashlib import sha256
import io
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from quantit.observatory.sources import get_bytes
from quantit.research import futures_data
from . import core, macro, vx, vx_v2

PLAN = Path(__file__).resolve().parents[3] / "research/VX_V3_PLAN.md"
PLAN_HASH = "fa0f28b3dadd44e8225c5920af40f5527621fccb49b8300cc9fb3226d325e3d9"
SOURCES = {
    k: f"https://cdn.cboe.com/api/global/us_indices/daily_prices/{k}_History.csv"
    for k in ("VIX", "VIX3M", "VVIX", "SKEW")
}
FACTORS = {
    "inversion": "VIX 相对三月 VIX 溢价",
    "twist": "五期波动率期限比变化",
    "vvix": "VVIX 水平",
    "vvix5": "VVIX 五期变化率",
    "vvix_rank": "VVIX 一年百分位",
    "skew_rank": "SKEW 一年百分位",
}
CANDIDATES = ("option", "guard", "rapid")
MODELS = {
    "option": dict(title="VX 期权增强", role="candidate",
                   description="六项期权信号加入量价与宏观森林。五日平均预测空头毛利超过开平费用才空一张。"),
    "guard": dict(title="VX 压力暂停", role="candidate",
                  description="期权增强基础上，短期波动率倒挂、VVIX 处于前一成且 VX 近三期上涨时暂停空单。"),
    "rapid": dict(title="VX 回落恢复", role="candidate",
                  description="沿用压力暂停条件，若当日 VX 同合约点差不再上涨，解除暂停。"),
    "forest": dict(title="二代量价森林", role="control",
                   description="沿用二代十五项量价变量和毛利阈值，每年更新训练，作对照。"),
    "macro": dict(title="去期权消融", role="ablation",
                  description="只用量价和四项滞后宏观输入，去掉六项新增特征及依赖它们的开关。"),
}
COLUMNS = {"forest": vx_v2.MARKET, "macro": vx_v2.MARKET + vx_v2.EXTERNAL,
           "option": vx_v2.MARKET + vx_v2.EXTERNAL + list(FACTORS)}
PERIODS = {"validation": ("2020-01-01", "2024-01-01"), "test": ("2024-01-01", "2100-01-01")}


def _encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


def parse_close(symbol, payload):
    table = pd.read_csv(io.BytesIO(payload))
    if symbol not in SOURCES or "DATE" not in table:
        raise ValueError("Invalid Cboe index")
    dates = pd.DatetimeIndex(pd.to_datetime(table.pop("DATE"), format="%m/%d/%Y"))
    if dates.empty or dates.hasnans or not dates.is_monotonic_increasing or not dates.is_unique:
        raise ValueError("Missing, duplicate or unsorted Cboe observation")
    if symbol in ("VIX", "VIX3M"):
        if list(table) != ["OPEN", "HIGH", "LOW", "CLOSE"] or not table.CLOSE.between(table.LOW, table.HIGH).all():
            raise ValueError("Unexpected OHLC")
        values = table.CLOSE
    elif list(table) == [symbol]:
        values = table[symbol]
    else:
        raise ValueError(f"Unexpected Cboe columns for {symbol}")
    if not np.isfinite(values).all() or (values <= 0).any():
        raise ValueError(f"Invalid Cboe close for {symbol}")
    return pd.Series(values.to_numpy(dtype=float), index=dates, name=symbol)


def load_options(raw):
    raw.mkdir(parents=True, exist_ok=True)
    series, origins = [], []
    for symbol, url in SOURCES.items():
        file = raw / f"{symbol}.csv"
        blob = file.read_bytes() if file.is_file() else get_bytes(url)
        s = parse_close(symbol, blob)
        if not file.exists():
            with TemporaryDirectory(dir=raw) as folder:
                temp = Path(folder) / file.name
                temp.write_bytes(blob)
                temp.replace(file)
        series.append(s)
        origins.append(dict(symbol=symbol, url=url, rows=len(s), start=str(s.index.min().date()),
                            end=str(s.index.max().date()), sha256=sha256(blob).hexdigest()))
    return pd.concat(series, axis=1, join="inner").sort_index(), origins


def lagged_options(quotes, dates):
    """Use only complete shared observations strictly before the signal date."""
    if (quotes.index.has_duplicates or not quotes.index.is_monotonic_increasing
            or quotes.index.hasnans or not np.isfinite(quotes.values).all() or (quotes <= 0).any().any()):
        raise ValueError("Invalid shared options panel")
    ratio = quotes.VIX / quotes.VIX3M
    f = pd.DataFrame(dict(
        observed=quotes.index, inversion=ratio - 1., twist=ratio.diff(5), vvix=quotes.VVIX,
        vvix5=quotes.VVIX.pct_change(5, fill_method=None),
        vvix_rank=quotes.VVIX.rolling(252).rank(pct=True),
        skew_rank=quotes.SKEW.rolling(252).rank(pct=True)))
    f.index = quotes.index + pd.Timedelta(days=1)
    aligned = f.reindex(dates, method="ffill", tolerance=pd.Timedelta(days=6))
    if (aligned.observed.isna().any() or (aligned.observed >= aligned.index).any()
            or not np.isfinite(aligned[list(FACTORS)]).all().all()):
        raise ValueError("Missing, premature or stale options input")
    return aligned


def decide(inputs, scores):
    """No entry/exit labels or future returns are supplied to the order rules."""
    if set(scores) != set(COLUMNS) or any(not x.index.equals(inputs.index) for x in scores.values()):
        raise ValueError("Misaligned forecasts")
    means = pd.DataFrame({k: v.profit.rolling(5).mean() for k, v in scores.items()})
    active = means.gt(vx_v2.ROUND_TRIP)
    blocked = inputs.inversion.gt(0) & inputs.vvix_rank.ge(.90) & inputs.mom3.gt(0)
    active["guard"] = active.option & ~blocked
    active["rapid"] = active.option & ~(blocked & inputs.ret.gt(0))
    if not np.isfinite(means.iloc[4:]).all().all() or len(means) <= 4:
        raise ValueError("Incomplete five-session forecasts")
    return -active.iloc[4:].astype(int), means.iloc[4:]


def stage(frame, name):
    start, stop = PERIODS[name]
    sub = frame[frame.entry.ge(start) & frame.exit.lt(stop)]
    decisions, predictions, folds, fits = [], [], [], []
    for year, rows in sub.groupby(sub.entry.dt.year):
        cutoff = rows.date.min()
        train = frame[frame.mature.lt(cutoff)]
        if train.empty or not train.date.lt(cutoff).all() or not rows.date.lt(rows.entry).all():
            raise ValueError("Invalid training maturity")
        info = dict(year=int(year), n=len(train), cutoff=str(cutoff.date()), last=str(train.mature.max().date()))
        folds.append(info)
        idx = frame.index.get_loc(cutoff)
        if idx < 4:
            raise ValueError("Insufficient pre-entry history")
        inputs = frame.iloc[idx-4:idx+len(rows)][COLUMNS["option"]]
        scores = {}
        for key, columns in COLUMNS.items():
            record = vx_v2.forest_record(train, columns)
            scores[key] = vx_v2.evaluate(inputs, record)
            fits.append(dict(year=info["year"], model=key, body=_encode(record).decode()))
        pos, means = decide(inputs, scores)
        if not pos.index.equals(rows.index):
            raise ValueError("Annual forecast boundary mismatch")
        decisions.append(pos)
        predictions.append(means)
    position = pd.concat(decisions)
    forecasts = pd.concat(predictions)
    if not position.index.equals(sub.index):
        raise ValueError("Decision coverage mismatch")
    base = vx.replay(sub, pd.Series(-1, index=sub.index))
    paths = {}
    for key in MODELS:
        p = vx.replay(sub, position[key])
        forecast = key if key in COLUMNS else "option"
        paths[key] = p.assign(base=base.net, stressBase=base.stress, stage=name, model=key,
                              score=forecasts[forecast].values, observed=sub.observed.values)
    return paths, folds, fits, base


def factor_ic(frame, name):
    start, stop = PERIODS[name]
    used = frame[frame.entry.ge(start) & frame.mature.lt(stop)]
    if not np.isfinite(used[[*FACTORS, "profit"]]).all().all():
        raise ValueError("Unsettled or missing return")
    ic = used[list(FACTORS)].rank().corrwith(used.profit.rank())
    if not np.isfinite(ic).all():
        raise ValueError("Constant factor")
    return ic.to_dict(), len(used)


def _lock(folder, version, validation):
    """Write the validation-only decision before executing the later folds."""
    metrics = {}
    for key in CANDIDATES:
        m = core.stats(validation[key].net, 252)
        metrics[key] = dict(annual=m["annual"], drawdown=m["drawdown"],
                            score=m["annual"]+.5*m["drawdown"])
    winner = max(CANDIDATES, key=lambda k: metrics[k]["score"])
    decision = dict(version=version, scores=metrics, winner=winner, planHash=PLAN_HASH)
    path = folder / f"decision-{version}.json"
    serialized = _encode(decision)
    if path.exists():
        if path.read_bytes() != serialized:
            raise ValueError("Validation decision differs from the saved checkpoint")
    else:
        with path.open("xb") as stream:
            stream.write(serialized)
    return decision


def _write_db(path, quotes, origins, frame, fits, folds, ledger, report):
    with closing(sqlite3.connect(path)) as db, db:
        quotes.to_sql("closes", db, index_label="observed")
        pd.DataFrame(origins).to_sql("sources", db, index=False)
        frame[["date", "observed", *COLUMNS["option"], "entry", "exit", "mature", "profit", "adverse"]].to_sql(
            "features", db, index=False)
        pd.DataFrame(fits).to_sql("fits", db, index=False)
        pd.DataFrame(folds).to_sql("folds", db, index=False)
        ledger.to_sql("ledger", db, index=False)
        db.execute("CREATE UNIQUE INDEX flow ON ledger(stage,model,date)")
        db.execute("CREATE UNIQUE INDEX train ON fits(year,model)")
        db.execute("CREATE TABLE study(body TEXT NOT NULL)")
        db.execute("INSERT INTO study VALUES(?)", (_encode(report).decode(),))
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("Invalid VX research database")


def build(root=macro.ROOT):
    root = Path(root).expanduser().resolve()
    folder = root / "round3" / "futures"
    if sha256(PLAN.read_bytes()).hexdigest() != PLAN_HASH:
        raise ValueError("Unexpected experiment protocol")
    quotes, origins = load_options(folder / "raw")
    db = root / "futures.sqlite3"
    files = [db, root / "macro.sqlite3", *(folder / "raw" / f"{k}.csv" for k in SOURCES)]
    def hashes():
        return {p.name: sha256(p.read_bytes()).hexdigest() for p in files}
    source = hashes()
    if any(source[f'{o["symbol"]}.csv'] != o["sha256"] for o in origins):
        raise ValueError("Inconsistent raw snapshots")
    code = {p.name:sha256(p.read_bytes()).hexdigest() for p in map(Path, [__file__, vx.__file__, vx_v2.__file__])}
    version = sha256(_encode(dict(source=source, code=code, plan=PLAN_HASH))).hexdigest()[:16]
    frame = vx_v2.features(futures_data.load_vx(db), root)
    frame = frame.join(lagged_options(quotes, frame.index))
    paths, folds, fits, factors, counts = {}, [], [], {}, {}
    validation, prior, records, base = stage(frame, "validation")
    vx_v2.audit(base, db)
    for path in validation.values():
        vx_v2.audit(path, db)
    decision = _lock(folder, version, validation)
    print("Locked selection", decision, flush=True)
    paths["validation"] = validation
    folds.extend(prior)
    fits.extend(records)
    test, later, records, base = stage(frame, "test")
    vx_v2.audit(base, db)
    for path in test.values():
        vx_v2.audit(path, db)
    paths["test"] = test
    folds.extend(later)
    fits.extend(records)
    for name in PERIODS:
        factors[name], counts[name] = factor_ic(frame, name)
    ledger = pd.concat([path for group in paths.values() for path in group.values()], ignore_index=True)
    report = dict(
        kind="futures", version=version, winner=decision["winner"], models=MODELS, folds=folds,
        factors=[dict(key=k, title=title, validation=factors["validation"][k], test=factors["test"][k])
                 for k, title in FACTORS.items()],
        note="VX 标准月合约，最多空一张，下一结算调仓。期权指标至少延后一天。每边 53 美元，未模拟保证金与强平。复核样本已用于前轮探索。",
        icCount=counts, source=source, planHash=PLAN_HASH, code=code,
        checkpoint=f"decision-{version}.json", selection=decision["scores"],
        metrics={name:{k:vx_v2._summarize(p) for k,p in group.items()} for name, group in paths.items()},
    )
    with TemporaryDirectory(dir=folder) as tmp:
        dest = Path(tmp)
        ledger.to_csv(dest / "ledger.csv", index=False, date_format="%Y-%m-%d")
        report["ledgerSha256"] = sha256((dest / "ledger.csv").read_bytes()).hexdigest()
        _write_db(dest / "study.sqlite3", quotes, origins, frame, fits, folds, ledger, report)
        (dest / "study.json").write_bytes(_encode(report))
        if source != hashes():
            raise ValueError("Changed VX inputs")
        for name in ("ledger.csv", "study.sqlite3", "study.json"):
            (dest / name).replace(folder / name)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=macro.ROOT)
    data = build(parser.parse_args().root)
    print(data["version"], data["winner"])
    for stage_name, results in data["metrics"].items():
        for k, r in results.items():
            print(stage_name, k, {n:round(r[n], 5) for n in ("annual","base","drawdown","stress","trimmed","cost")})
