"""Reproducible value-strategy evaluation, including actual A-share constraints.

python -m quantit.research.cn_quality --refresh --start 2016-10-24
Prices are nominal for fills/actions, adjusted only for signals. No leverage.
Results remain exploratory because the candidate set and financial vintages
are not a survivor-free historical stock master.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

import numpy as np
import pandas as pd

from quantit.data.cn_quality import data_root, load_panels, refresh, atomic_json, yahoo_prices
from quantit.data.cn_quality_pool import CANDIDATES, POOL_VERSION
from quantit.strategy.cn_book import CNQualityBookStrategy
from quantit.research.universes import CN_LEGACY_QUALITY


def metrics(curve: pd.DataFrame, trades: list[dict], initial=1_000_000.) -> dict:
    if curve.empty:
        return {}
    eq = curve.equity
    ret = eq.pct_change().dropna()
    years = max((curve.index[-1] - curve.index[0]).days / 365.25, 1 / 365.25)
    vol = float(ret.std() * np.sqrt(242))
    return {"total_return": float(eq.iloc[-1] / initial - 1), "cagr": float((eq.iloc[-1] / initial) ** (1 / years) - 1),
            "max_drawdown": float((eq / eq.cummax() - 1).min()),
            "sharpe": float(ret.mean() * 242 / vol) if vol > 0 else 0.,
            "annual_volatility": vol, "fills": len(trades), "completed_cycles": sum(t.get("closed_cycle", False) for t in trades), "average_exposure": float(curve.exposure.mean()),
            "costs": float(sum(t["fee"] + t["slippage"] for t in trades)),
            "turnover_annual": float(sum(t["notional"] for t in trades) / eq.mean() / years),
            "begin": str(curve.index[0].date()), "end": str(curve.index[-1].date())}


def legacy_targets(panels, day):
    # Preserve the old 252-day/skip-0 promoted momentum overlay for comparison.
    from quantit.strategy.hk_book import quality_sleeve, quality_name_targets
    frames = {}
    for s in CN_LEGACY_QUALITY:
        if s in panels:
            f = panels[s].loc[:day].tail(300).copy()
            f["close"] = f.signal_close
            frames[s] = f
    if not frames:
        return {}
    sleeve, _ = quality_sleeve(frames, lookback=252, skip=0, invested_on=.9, risk_off_scale=.5,
        target_vol=.30, vol_lookback=20, vol_floor=.05, asof=day, invested_strong=.95, strong_mom=.2)
    return quality_name_targets(frames, list(frames), sleeve, day, vol_lookback=20, vol_floor=.05,
                                weighting="dual_mom", lookback=252, skip=0)


def replay(panels: dict[str, pd.DataFrame], start: str, end: str, variant="stabilized", params=None,
           cost_multiplier=1., initial=1_000_000., commission_rate=.0003, slippage_rate=.0005, stamp_duty_rate=None,
           strategy_class=CNQualityBookStrategy, record_details=False):
    options = {"entry_mode": "direct" if variant == "direct" else "stabilized"}
    options.update(params or {})
    if variant == "no_sector_cap":
        options["max_sector_weight"] = .8
    strategy = strategy_class(**options)
    frames = {s: f.loc[:end] for s, f in panels.items()}
    if variant == "no_quality":
        frames = {s: f.assign(quality_ok=True) if s in CANDIDATES else f for s, f in frames.items()}
    calendar = sorted(set().union(*(set(f.loc[start:end].index) for f in frames.values())))
    cash, receivable = initial, 0.
    pending_dividends = []
    holdings, last_prices, state = {}, {}, {}
    cost_basis = {}  # Research execution context; weighted actual fills, including buy fees.
    pending = None
    records, trades, rejects, decisions = [], [], [], []
    daily_positions, gate_counts, passive_targets = [], {}, {}
    last_quality_review = None
    maps = {s: {d: row for d, row in f.iterrows()} for s, f in frames.items()}
    for day in calendar:
        bars = {s: rows[day] for s, rows in maps.items() if day in rows}
        for s, row in bars.items():
            qty = holdings.get(s, 0)
            split = float(row.get("stock_splits", 1.) or 1.)
            dividend = qty * split * float(row.get("dividends", 0.)) * .8
            if qty and split != 1:
                holdings[s] = int(round(qty * split))
                if s in cost_basis:
                    cost_basis[s]["average_cost"] /= split
                    cost_basis[s]["first_price"] /= split
                    cost_basis[s]["peak_quantity"] *= split
            if dividend:
                receivable += dividend
                pending_dividends.append((day + pd.Timedelta(days=30), dividend))
        due = sum(v for date, v in pending_dividends if date <= day)
        cash += due; receivable -= due
        pending_dividends = [(date, v) for date, v in pending_dividends if date > day]
        if pending is not None:
            weights, signal_equity, signal_day, changed = pending
            for side in ("sell", "buy"):
                for s in sorted(changed):
                    row = bars.get(s)
                    if row is None:
                        continue
                    price = float(row.open)
                    if not np.isfinite(price) or price <= 0 or row.volume <= 0:
                        continue
                    desired = int(signal_equity * weights.get(s, 0) / price / 100) * 100
                    current = holdings.get(s, 0)
                    delta = desired - current
                    if record_details and side == "buy" and weights.get(s, 0) > 0 and not desired and not current:
                        rejects.append({"date": str(day.date()), "symbol": s, "reason": "目标仓位不足一手", "side": side})
                    if (side == "buy" and delta <= 0) or (side == "sell" and delta >= 0):
                        continue
                    if current and desired and abs(delta) / current <= strategy.turnover_band:
                        continue
                    prev = last_prices.get(s)
                    reference = prev / float(row.get("stock_splits", 1.)) - float(row.get("dividends", 0.)) if prev else None
                    limit = .195 if s.startswith(("300", "301", "688")) else .095
                    jump = price / reference - 1 if reference and reference > 0 else 0
                    if (side == "buy" and jump >= limit) or (side == "sell" and jump <= -limit):
                        rejects.append({"date": str(day.date()), "symbol": s, "reason": "开盘涨跌停方向无法成交"}); continue
                    idx = frames[s].index.searchsorted(day)
                    cap = int(float(frames[s].iloc[idx - 1].volume) * .01 / 100) * 100 if idx else 0
                    qty = min(abs(delta), cap)
                    if side == "buy":
                        qty = int(qty // 100) * 100
                    elif qty != current:
                        qty = int(qty // 100) * 100
                    slip = slippage_rate * cost_multiplier
                    fill = price * (1 + slip if side == "buy" else 1 - slip)
                    stamp = ((.001 if day < pd.Timestamp("2023-08-28") else .0005) if stamp_duty_rate is None else stamp_duty_rate) if side == "sell" else 0
                    def fee(q):
                        return max(5. * cost_multiplier, q * fill * commission_rate * cost_multiplier) + q * fill * stamp * cost_multiplier
                    if side == "buy":
                        affordable = max(0, int((cash - 5. * cost_multiplier) / (fill * (1 + commission_rate * cost_multiplier)) / 100) * 100)
                        qty = min(qty, affordable)
                    if qty <= 0:
                        if record_details:
                            rejects.append({"date": str(day.date()), "symbol": s, "reason": "资金/成交量不足以成交整手", "side": side})
                        continue
                    notional, charge = qty * fill, fee(qty)
                    cash += notional - charge if side == "sell" else -notional - charge
                    holdings[s] = current + (qty if side == "buy" else -qty)
                    if side == "buy":
                        ledger = cost_basis.setdefault(s, {"average_cost": 0., "first_price": fill,
                            "buy_count": 0, "entry_day": str(day.date()), "peak_quantity": 0})
                        ledger["average_cost"] = (current * ledger["average_cost"] + notional + charge) / holdings[s]
                        ledger["buy_count"] += 1
                        ledger["last_buy_day"] = str(day.date())
                        ledger["peak_quantity"] = max(ledger["peak_quantity"], holdings[s])
                    elif not holdings[s]:
                        cost_basis.pop(s, None)
                    trades.append({"date": str(day.date()), "signal_day": str(signal_day.date()), "symbol": s, "side": side,
                        "quantity": qty, "closed_cycle": side == "sell" and holdings[s] == 0, "price": fill, "fee": charge, "notional": notional, "slippage": qty * price * slip})
        for s, row in bars.items():
            last_prices[s] = float(row.close)
        invested = sum(q * last_prices.get(s, 0) for s, q in holdings.items())
        equity = cash + receivable + invested
        held = {s: q * last_prices.get(s, 0) / equity for s, q in holdings.items() if q > 0}
        if record_details:
            daily_positions.extend({"date": str(day.date()), "symbol": s, "quantity": holdings[s], "weight": w,
                                    "value": holdings[s] * last_prices[s],
                                    "average_cost": cost_basis[s]["average_cost"],
                                    "floating_return": last_prices[s] / cost_basis[s]["average_cost"] - 1}
                                   for s, w in held.items())
        records.append({"date": day, "equity": equity, "cash": cash, "receivable": receivable, "exposure": invested/equity})
        if variant in {"direct", "stabilized", "no_quality", "no_sector_cap", "single_entry"}:
            if hasattr(strategy, "set_execution_context"):
                strategy.set_execution_context({"equity": equity, "positions": {
                    s: {**cost_basis[s], "quantity": holdings[s], "price": last_prices[s]}
                    for s in held}})
            targets, state, diagnostic = strategy.evaluate(frames, day, held, state)
            if variant == "single_entry":
                targets = {s: strategy.max_name_weight if w > held.get(s, 0) else w for s, w in targets.items()}
                for sector in {CANDIDATES[s]["sector"] for s in targets if s in CANDIDATES}:
                    group = [s for s in targets if CANDIDATES.get(s, {}).get("sector") == sector]
                    sector_total = sum(targets[s] for s in group)
                    if sector_total > strategy.max_sector_weight:
                        for s in group: targets[s] *= strategy.max_sector_weight / sector_total
                total = sum(targets.values())
                if total > strategy.max_gross:
                    targets = {s: w * strategy.max_gross / total for s, w in targets.items()}
            for s, d in diagnostic.items():
                if record_details:
                    gate_counts[d["reason"]] = gate_counts.get(d["reason"], 0) + 1
                if d["action"] in {"add", "exit", "reduce"}:
                    decisions.append({"date": str(day.date()), "symbol": s, **d})
        elif variant == "legacy":
            targets = legacy_targets(frames, day)
        elif variant in {"buy_hold", "market"}:
            names = [s for s in bars if (s in CANDIDATES if variant == "buy_hold" else s == "510300.SS")]
            if not passive_targets and names:
                passive_targets = {s: .95 / len(names) for s in names}
            targets = {**held, **{s: w for s, w in passive_targets.items() if not holdings.get(s, 0)}}
        elif variant == "quality_hold":
            if last_quality_review is None or (day - last_quality_review).days >= 30:
                eligible = [s for s, row in bars.items() if s in CANDIDATES and bool(row.get("quality_ok", False)) and bool(row.get("financial_fresh", False))]
                targets = {s: min(.1, .8 / len(eligible)) for s in eligible} if eligible else {}
                # Match sector risk budget; avoid calling a concentrated quality basket a neutral baseline.
                for sector in {CANDIDATES[s]["sector"] for s in targets}:
                    names = [s for s in targets if CANDIDATES[s]["sector"] == sector]
                    total = sum(targets[s] for s in names)
                    if total > .25:
                        for s in names: targets[s] *= .25 / total
                last_quality_review = day
            else:
                targets = held
        else:
            raise ValueError(variant)
        changed = {s for s in set(targets) | set(held) if abs(targets.get(s, 0) - held.get(s, 0)) > 1e-8}
        pending = (targets, equity, day, changed)
        if cash < -1e-6:
            raise AssertionError("Negative cash")
    curve = pd.DataFrame(records).set_index("date")
    return {"metrics": metrics(curve, trades, initial), "curve": curve, "trades": trades, "rejects": rejects, "decisions": decisions,
            "holdings": holdings, "last_prices": last_prices, "daily_positions": daily_positions, "gate_counts": gate_counts}


def opportunity_statistics(panels, asof):
    """Historical threshold events; explicitly separate censored unfinished episodes."""
    output = []
    for symbol, f in panels.items():
        if symbol not in CANDIDATES:
            continue
        f = f.loc[:asof]
        qualified = (f.quality_ok.fillna(False) & f.financial_fresh.fillna(False) & f.discount.ge(.20))
        starts = qualified & ~qualified.shift(1, fill_value=False)
        recovered, durations, losses, censored = 0, [], [], 0
        for date in f.index[starts]:
            pos = f.index.get_loc(date)
            future = f.iloc[pos+1:pos+243]
            hits = future.index[future.discount.le(0) & future.quality_ok.fillna(False)]
            if len(hits):
                recovered += 1
                finish = hits[0]
                durations.append((finish-date).days)
                period = f.loc[date:finish]
            else:
                if len(future) < 242: censored += 1
                period = f.iloc[pos:pos+243]
            losses.append(float((period.signal_close / f.loc[date, "signal_close"] - 1).min()))
        row = f.iloc[-1]
        output.append({"symbol": symbol, "name": CANDIDATES[symbol]["name"], "sector": CANDIDATES[symbol]["sector"],
            "quality_ok": bool(row.quality_ok), "quality_reason": row.quality_reason, "financial_fresh": bool(row.financial_fresh),
            "volatility": float(row.volatility) if np.isfinite(row.volatility) else None,
            "discount": float(row.discount) if np.isfinite(row.discount) else None,
            "episodes": int(starts.sum()), "recovered_within_242_sessions": recovered, "right_censored": censored,
            "median_recovery_calendar_days": float(np.median(durations)) if durations else None,
            "worst_episode_drawdown": min(losses) if losses else None})
    return output


def backtest_result(panels, data, params, symbol, initial_cash, active_from=None, metric_start=None, metric_end=None, **costs):
    """Adapter for the common walk-forward API; same constrained executor as this study."""
    from quantit.engine.backtester import BacktestResult
    from quantit.engine.portfolio import Portfolio, Position
    from quantit.engine.broker import Trade, OrderSide
    from quantit.analysis.metrics import compute_metrics
    if not isinstance(data, dict) or not data:
        raise ValueError("CN quality needs a symbol-to-daily-panel map")
    cal = sorted(set().union(*(set(f.index) for f in data.values())))
    selected = {}
    for name, raw in data.items():
        if name not in panels:
            continue
        f = panels[name]
        common = raw.index.intersection(f.index)
        if not np.allclose(raw.loc[common, "close"], f.loc[common, "close"], equal_nan=True):
            raise ValueError("CN quality prices must match the financial valuation snapshot")
        selected[name] = f.loc[:cal[-1]]
    if not selected:
        raise ValueError("Missing matching financial panels")
    start = pd.Timestamp(active_from) if active_from is not None else cal[0]
    opts = {k: v for k, v in costs.items() if v is not None}
    replayed = replay(selected, str(start.date()), str(cal[-1].date()), params=params, initial=initial_cash, **opts)
    curve = replayed["curve"]
    portfolio = Portfolio(initial_cash)
    portfolio.cash = float(curve.cash.iloc[-1])
    for name, quantity in replayed["holdings"].items():
        portfolio.positions[name] = Position(name, quantity, replayed["last_prices"].get(name, 0))
    trades = [Trade(str(i), t["symbol"], OrderSide(t["side"]), t["quantity"], t["price"], t["fee"],
                    pd.Timestamp(t["date"]).to_pydatetime()) for i, t in enumerate(replayed["trades"])]
    result = BacktestResult(curve.equity, trades, portfolio, symbol, curve.index[0].to_pydatetime(), curve.index[-1].to_pydatetime())
    return {"params": params, "metrics": compute_metrics(result, start=metric_start, end=metric_end), "result": result}


def quality_index(panels, start, end):
    """Internal monthly quality index, next-session total returns; no trading alpha claim."""
    frames = {s: f for s, f in panels.items() if s in CANDIDATES}
    prices = pd.concat({s: f.signal_close for s, f in frames.items()}, axis=1).loc[start:end]
    returns = prices.pct_change(fill_method=None).fillna(0)
    weights, level, month, records = {}, 1000., None, []
    for day, daily in returns.iterrows():
        contributions = {s: weights.get(s, 0) * (1 + float(daily.get(s, 0))) for s in weights}
        cash = 1 - sum(weights.values())
        growth = cash + sum(contributions.values())
        level *= growth
        weights = {s: w / growth for s, w in contributions.items()} if growth else {}
        if month != (day.year, day.month):
            eligible = []
            for s, f in frames.items():
                pos = f.index.searchsorted(day, side="right")
                if pos and bool(f.iloc[pos-1].quality_ok) and bool(f.iloc[pos-1].financial_fresh):
                    eligible.append(s)
            weights = {s: 1 / len(eligible) for s in eligible} if eligible else {}
            month = (day.year, day.month)
        records.append({"date": day, "index": level, "members": len(weights), "cash_weight": 1 - sum(weights.values())})
    return pd.DataFrame(records).set_index("date")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--start", default="2016-10-24")
    parser.add_argument("--end", default=str(pd.Timestamp.now(tz="Asia/Shanghai").date()))
    parser.add_argument("--output", type=Path, default=Path("research/cn-quality-value"))
    args = parser.parse_args()
    if args.refresh:
        manifest = refresh(end=args.end)
        print(f"Downloaded {len(manifest['symbols'])} names; errors={manifest['errors']}", flush=True)
        if manifest["errors"]:
            raise SystemExit("Incomplete snapshot; previous complete snapshot retained")
    pointer = data_root() / "current.json"
    manifest = json.loads(pointer.read_text()) if pointer.exists() else {}
    panels = load_panels(snapshot=manifest) if manifest else {}
    if len(panels) != len(CANDIDATES):
        raise SystemExit("Complete financial/price snapshot required; run with --refresh")
    args.output.mkdir(parents=True, exist_ok=True)
    results = {}
    coverage = pd.concat({s: (f.financial_fresh & f.multiple.notna() & f.price_valid).astype(float)
                          for s, f in panels.items()}, axis=1).fillna(0).mean(axis=1).loc[args.start:args.end]
    coverage.to_csv(args.output / "financial-coverage.csv", header=["coverage"])
    sufficient = coverage.rolling(20, min_periods=20).min().ge(.8)
    if not sufficient.any():
        atomic_json(args.output / "report.json", {"validation_status": "blocked_by_financial_vintages", "coverage": float(coverage.mean())})
        raise SystemExit("Insufficient historical financial availability; cannot infer strategy performance")
    evaluation_start = str(sufficient.index[sufficient][0].date())
    print(f"Requested {args.start}; common financial coverage starts {evaluation_start}. Earlier periods are NOT performance evidence.", flush=True)
    # Exact old pool and broad-market baseline, downloaded separately from the new pool.
    import requests
    reference_sources = {}
    for symbol in ("601318.SS", "510300.SS"):
        path = args.output / f"{symbol}-reference-source.json"
        existing_daily = path.exists() and json.loads(path.read_text())["chart"]["result"][0].get("meta", {}).get("dataGranularity") == "1d"
        if not existing_daily:
            response = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
                params={"range": "10y", "interval": "1d", "events": "div,splits"},
                headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
            response.raise_for_status()
            atomic_json(path, response.json())
        panels[symbol] = yahoo_prices(json.loads(path.read_text())).loc[:args.end]
        reference_sources[symbol] = str(path)
    for variant in ("stabilized", "direct", "quality_hold", "buy_hold", "legacy", "market", "no_quality", "no_sector_cap", "single_entry"):
        print(f"Evaluating {variant}", flush=True)
        result = replay(panels, evaluation_start, args.end, variant)
        results[variant] = result["metrics"]
        result["curve"].to_csv(args.output / f"{variant}-equity.csv")
        atomic_json(args.output / f"{variant}-trades.json", result["trades"])
        atomic_json(args.output / f"{variant}-decisions.json", result["decisions"])
        atomic_json(args.output / f"{variant}-execution-rejects.json", result["rejects"])
        print(json.dumps(result["metrics"], ensure_ascii=False), flush=True)
    # Fixed-rule chronological subperiods; not mislabeled as optimized walk-forward.
    windows = {}
    for start, end in [("2016-10-24", "2019-12-31"), ("2020-01-01", "2022-12-31"), ("2023-01-01", args.end)]:
        available = coverage.loc[start:end]
        enough = not available.empty and float(available.mean()) >= .8
        windows[f"{start}/{end}"] = {"financial_coverage": float(available.mean()) if not available.empty else 0.,
            "status": "eligible" if enough else "unverifiable_financial_vintages", "metrics": replay(panels, start, end)["metrics"] if enough else None}
    stress = replay(panels, evaluation_start, args.end, cost_multiplier=2.)["metrics"]
    quality_index(panels, evaluation_start, args.end).to_csv(args.output / "quality-index.csv")
    pool = opportunity_statistics(panels, args.end)
    report = {"pool_version": POOL_VERSION, "source_snapshot": manifest["snapshot"], "reference_sources": reference_sources, "generated_at": datetime.now(timezone.utc).isoformat(),
        "requested_start": args.start, "evaluation_start": evaluation_start,
        "financial_coverage_by_year": {str(k): float(v) for k, v in coverage.groupby(coverage.index.year).mean().items()},
        "comparisons": results, "chronological_subperiods": windows, "double_cost": stress, "pool": pool,
        "validation_status": "limited_history_not_validated", "limitations": manifest["limitations"] + [
            "Fixed rules evaluated retrospectively; not an independent prospective test", "Legacy pool comparison uses the exact original six names; current financial vintage limits apply to the new strategy",
            "Dividends taxed at conservative flat 20%, credited after assumed 30 days; actual payment dates/tax tiers unavailable",
            "Open limit proxy and 1% previous-volume cap; no order-book/queue simulation", "Current-candidate selection excludes historical delisted failures; no claim of survivor-free alpha"],
        "legacy_coverage": {"expected": list(CN_LEGACY_QUALITY), "available": [s for s in CN_LEGACY_QUALITY if s in panels]}}
    atomic_json(args.output / "report.json", report)
    print(f"Saved {args.output / 'report.json'}", flush=True)


if __name__ == "__main__":
    main()
