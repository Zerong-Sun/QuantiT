"""One-year CN experiment; isolated from live settings and conservative snapshots.

Announcement-aligned panels explicitly contain revision/selection bias. They
must never be installed as production evidence or called archival PIT data.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from quantit.data.cn_quality import atomic_json, build_panel, data_root, financial_events, load_panels, yahoo_prices
from quantit.data.cn_quality_pool import CANDIDATES
from quantit.research.cn_quality import replay, metrics
from quantit.strategy.cn_book import CNQualityBookStrategy


class CycleHarvestStrategy(CNQualityBookStrategy):
    """Research candidate: harvest fractions of actual cycle exposure, not name cap.

    Fixed cycle peak and persistent tier prevent geometric repeated liquidation.
    Parent risk exits and portfolio caps always take precedence.
    """
    def evaluate(self, panels, day, held_weights, state=None):
        targets, state, diagnostics = super().evaluate(panels, day, held_weights, state)
        for symbol, info in diagnostics.items():
            st = state["names"][symbol]
            held = held_weights.get(symbol, 0.)
            if held <= .001:
                st.pop("harvest_peak_weight", None)
                st.pop("harvest_tier", None)
                continue
            if not st.get("harvest_tier"):
                st["harvest_peak_weight"] = max(st.get("harvest_peak_weight", held), held)
            if info["action"] in {"exit", "blocked"} or info.get("discount") is None:
                continue
            discount = info["discount"]
            tier = 2 if discount <= 0 else (1 if discount <= .08 else 0)
            tier = max(tier, st.get("harvest_tier", 0))
            if not tier:
                continue
            cap = st["harvest_peak_weight"] * (3 - tier) / 3
            targets[symbol] = min(targets.get(symbol, held), cap, held)
            st.update(harvest_tier=tier, exiting=True)
            info["target"] = targets[symbol]
            if held - targets[symbol] > .003:
                info.update(action="reduce", reason=f"按本轮实际峰值仓位止盈：第{tier}/2档")
        return targets, state, diagnostics


EXPERIMENTS = {
    "baseline": {"harvest": False, "params": {}},
    "direct20": {"harvest": False, "params": {"entry_mode": "direct"}},
    "entry15": {"harvest": False, "params": {"entry_discount": .15, "min_upside": .15}},
    "harvest20": {"harvest": True, "params": {}},
    "harvest15": {"harvest": True, "params": {"entry_discount": .15, "min_upside": .15}},
    "harvest25": {"harvest": True, "params": {"entry_discount": .25}},
}


def score(m):
    """Prespecified utility, in return units; no annualizing short train windows."""
    if m.get("fills", 0) < 5 or m.get("max_drawdown", -1) < -.12:
        return None
    return m["total_return"] - .5 * abs(m["max_drawdown"])


def select_candidate(training):
    eligible = {k: score(m) for k, m in training.items() if score(m) is not None}
    if not eligible:
        return "baseline"
    winner = max(eligible, key=lambda k: (eligible[k], k == "baseline"))
    baseline = score(training["baseline"])
    return winner if baseline is None or eligible[winner] >= baseline + .002 else "baseline"


def prepare(output, manifest, reference_dir):
    root = data_root()
    source = root / "snapshots" / manifest["snapshot"] / "source"
    atomic_json(output / "source-manifest.json", manifest)
    strict = load_panels(snapshot=manifest)
    if set(strict) != set(CANDIDATES):
        raise ValueError("Complete candidate snapshot required")
    approximate, revisions = {}, []
    for symbol, meta in CANDIDATES.items():
        finance = source / f"{symbol}-financial.json"
        price = source / f"{symbol}-prices.json"
        for path in (finance, price):
            expected = manifest["sha256"][f"source/{path.name}"]
            if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                raise ValueError(f"Changed source {path}")
        rows = json.loads(finance.read_text())["result"]["data"]
        for r in rows:
            if str(r.get("UPDATE_DATE", ""))[:10] > str(r.get("NOTICE_DATE", ""))[:10]:
                revisions.append({"symbol": symbol, "period": r["REPORT_DATE"],
                                  "notice": r["NOTICE_DATE"], "update": r["UPDATE_DATE"]})
        shifted = [dict(r, UPDATE_DATE=r.get("NOTICE_DATE")) for r in rows]
        prices = yahoo_prices(json.loads(price.read_text()))
        approximate[symbol] = build_panel(prices, financial_events(shifted, meta["model"]), meta["model"])
    atomic_json(output / "revision-date-audit.json", revisions)
    references = {}
    for symbol in ("601318.SS", "510300.SS"):
        path = reference_dir / f"{symbol}-reference-source.json"
        raw = path.read_bytes()
        frozen = output / "reference-sources" / path.name
        frozen.parent.mkdir(exist_ok=True)
        frozen.write_bytes(raw)
        references[symbol] = {"file": str(frozen), "sha256": hashlib.sha256(raw).hexdigest()}
        frame = yahoo_prices(json.loads(raw))
        strict[symbol] = frame
        approximate[symbol] = frame
    atomic_json(output / "reference-manifest.json", references)
    return {"strict": strict, "announcement_approximate": approximate}


def simulate(panels, start, end, name="baseline", variant="stabilized", cost=1., details=False, initial=1_000_000.):
    config = EXPERIMENTS[name]
    # All rolling features are precomputed causally. Keep enough raw warmup for
    # the legacy 252-session comparison; no portfolio exists before start.
    begin = pd.Timestamp(start) - pd.Timedelta(days=600)
    frames = {s: f.loc[begin:end] for s, f in panels.items()}
    return replay(frames, start, end, variant=variant, params=config["params"], cost_multiplier=cost,
                  initial=initial, record_details=details,
                  strategy_class=CycleHarvestStrategy if config["harvest"] else CNQualityBookStrategy)


def save_result(path, result):
    path.mkdir(parents=True, exist_ok=True)
    result["curve"].to_csv(path / "equity.csv")
    for field in ("metrics", "trades", "rejects", "decisions", "daily_positions", "gate_counts"):
        atomic_json(path / f"{field}.json", result[field])


def diagnostics(result, panels):
    trades = result["trades"]
    rows = []
    for s in CANDIDATES:
        ts = [t for t in trades if t["symbol"] == s]
        qty, pnl, dividends = 0, 0., 0.
        by_day = {}
        for t in ts:
            by_day.setdefault(t["date"], []).append(t)
        for date, row in panels[s].loc[result["curve"].index[0]:result["curve"].index[-1]].iterrows():
            split = float(row.get("stock_splits", 1.))
            qty = int(round(qty * split))
            dividends += qty * float(row.get("dividends", 0.)) * .8
            for t in by_day.get(str(date.date()), []):
                qty += t["quantity"] * (1 if t["side"] == "buy" else -1)
                pnl += t["notional"] * (1 if t["side"] == "sell" else -1) - t["fee"]
        mark = qty * result["last_prices"].get(s, 0.)
        rows.append({"symbol": s, "name": CANDIDATES[s]["name"], "pnl_including_unrealized": pnl + mark + dividends,
                     "dividends_net_including_receivable": dividends, "ending_value": mark, "fills": len(ts),
                     "closed_cycles": sum(t["closed_cycle"] for t in ts)})
    total = sum(r["pnl_including_unrealized"] for r in rows)
    expected = result["curve"].equity.iloc[-1] - 1_000_000
    if abs(total - expected) > .01:
        raise AssertionError(f"Attribution does not reconcile: {total} != {expected}")
    return {"attribution": sorted(rows, key=lambda r: r["pnl_including_unrealized"]),
            "reject_reasons": dict(Counter(r["reason"] for r in result["rejects"])),
            "lot_blocked_names": sorted({r["symbol"] for r in result["rejects"] if r["reason"] == "目标仓位不足一手"}),
            "days_under_10pct_exposure": int(result["curve"].exposure.lt(.1).sum()),
            "most_common_gate_reasons": sorted(result["gate_counts"].items(), key=lambda x: -x[1])[:12]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("research/cn-quality-one-year-2026-10-25"))
    parser.add_argument("--start", default="2025-10-24")
    parser.add_argument("--split", default="2026-07-01")
    parser.add_argument("--end", default="2026-10-23")
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--reference-dir", type=Path, default=Path("research/cn-quality-value"))
    args = parser.parse_args()
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((args.manifest or data_root() / "current.json").read_text())
    # Persist the search contract before evaluating any candidate or test period.
    contract = {"start": args.start, "split": args.split, "end": args.end, "initial_cash": 1_000_000,
                "experiments": EXPERIMENTS, "objective": "train return - 0.5 * absolute drawdown; >=5 fills; drawdown<=12%; improvement>=0.2pp",
                "selection_data": "announcement_approximate through day before split only",
                "test_status": "chronologically withheld from parameter selection, previously observed historical market; not prospective/unseen data",
                "active_parameters_modified": False, "source_snapshot": manifest["snapshot"]}
    atomic_json(out / "experiment-contract.json", contract)
    modes = prepare(out, manifest, args.reference_dir)
    report = {"contract": contract, "coverage": {}, "baselines": {}, "training": {}, "test": {}, "continuous": {}, "diagnostics": {}}
    for mode, panels in modes.items():
        dest = out / mode
        dest.mkdir(exist_ok=True)
        coverage = pd.concat({s: (f.financial_fresh & f.discount.notna() & f.price_valid).astype(float)
                              for s, f in panels.items() if s in CANDIDATES}, axis=1).loc[args.start:args.end]
        coverage.to_csv(dest / "coverage.csv")
        report["coverage"][mode] = {"sessions": len(coverage), "mean": float(coverage.mean(axis=1).mean()),
            "monthly": {str(k.date()): float(v) for k, v in coverage.mean(axis=1).resample("MS").mean().items()}}
        result = simulate(panels, args.start, args.end, details=True)
        save_result(dest / "baseline", result)
        report["baselines"][mode] = result["metrics"]
        report["diagnostics"][mode] = diagnostics(result, panels)
        print("BASELINE", mode, result["metrics"], flush=True)
    # Comparators use exactly the same prices; only one copy is necessary.
    report["comparators"] = {}
    for variant in ("buy_hold", "legacy", "market"):
        result = simulate(modes["strict"], args.start, args.end, variant=variant)
        save_result(out / "comparators" / variant, result)
        report["comparators"][variant] = result["metrics"]
    train_end = str((pd.Timestamp(args.split) - pd.Timedelta(days=1)).date())
    for name in EXPERIMENTS:
        result = simulate(modes["announcement_approximate"], args.start, train_end, name)
        save_result(out / "training" / name, result)
        report["training"][name] = result["metrics"]
        print("TRAIN", name, result["metrics"], flush=True)
    selected = select_candidate(report["training"])
    report["selected"] = selected
    atomic_json(out / "selection-before-test.json", {"selected": selected, "training": report["training"], "contract": contract})
    print("FROZEN CANDIDATE", selected, flush=True)
    for mode, panels in modes.items():
        report["test"][mode], report["continuous"][mode] = {}, {}
        for name in dict.fromkeys(("baseline", selected)):
            result = simulate(panels, args.split, args.end, name, details=True)
            save_result(out / mode / "test" / name, result)
            report["test"][mode][name] = result["metrics"]
            continuous = simulate(panels, args.start, args.end, name, details=True)
            save_result(out / mode / "continuous" / name, continuous)
            curve = continuous["curve"]
            capital = float(curve.loc[curve.index < args.split, "equity"].iloc[-1])
            segment = curve.loc[args.split:].copy()
            # Include prior close as zero-return anchor for drawdown/returns.
            anchor = curve.loc[curve.index < args.split].tail(1)
            carried = pd.concat([anchor, segment])
            carried_trades = [t for t in continuous["trades"] if t["date"] >= args.split]
            report["continuous"][mode][name] = {"full_year": continuous["metrics"],
                "test_with_carried_positions": metrics(carried, carried_trades, capital)}
            print("TEST", mode, name, result["metrics"], flush=True)
    report["stress"] = {}
    for name in dict.fromkeys(("baseline", selected)):
        stress = simulate(modes["announcement_approximate"], args.split, args.end, name, cost=2.)
        save_result(out / "stress" / name, stress)
        report["stress"][name] = stress["metrics"]
    # A fixed harvest candidate is separately tested if the train winner is baseline;
    # no selecting a new winner after inspecting test results.
    if selected == "baseline":
        r = simulate(modes["announcement_approximate"], args.split, args.end, "harvest20")
        save_result(out / "structural-retest" / "harvest20", r)
        report["structural_retest"] = r["metrics"]
        base_curve = pd.read_csv(out / "announcement_approximate/test/baseline/equity.csv", index_col=0, parse_dates=True)
        report["structural_retest_identical_path"] = bool(np.allclose(base_curve.equity, r["curve"].equity, rtol=0, atol=.0001))
    report["validation_status"] = "research_only_revision_and_selection_bias_no_automatic_promotion"
    report["limitations"] = ["Current 24-name list selected after test dates; survivor/selection bias",
        "Announcement approximation uses latest revised values at original notice dates: not archival PIT evidence",
        "Strict full-year run often holds cash because prior annual reports/TTM are unavailable; measures data-gated behavior",
        "Only one historical year; test excluded from selection but some historical outcomes were previously reviewed",
        "Zero cash interest; costs and next-open/limit/volume proxies, not order-book execution",
        "Flat 20% dividend tax and assumed 30-day payment delay; per-share earnings/share-count approximation",
        "CSI300 ETF source lacks 2025-10-24; benchmark waits for first available signal and next open",
        "Test starts with fresh 1 million cash; continuous carried-position results are separately reported"]
    atomic_json(out / "report.json", report)
    print("SAVED", out / "report.json", flush=True)


if __name__ == "__main__":
    main()
