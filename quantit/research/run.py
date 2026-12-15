"""CLI entry for walk-forward research."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pandas as pd

from quantit.research.params import research_dir
from quantit.research.promote import maybe_promote
from quantit.research.report import regime_summary, render_study, write_folds_csv
from quantit.research.specs import get_spec
from quantit.research.universes import (
    CN_QUALITY,
    CN_QUALITY_MARKET,
    US_QUALITY,
    US_QUALITY_BENCHMARK,
    YAHOO_ALIASES,
    traded_universe,
)
from quantit.research.walk_forward import StudyResult, walk_forward


def _combine(studies: list[StudyResult]) -> StudyResult:
    if len(studies) == 1:
        return studies[0]
    base = studies[0]
    n = len(studies)
    last_params = [dict(s.best_params) for s in studies if s.best_params]
    if last_params:
        keys = [json.dumps(p, sort_keys=True, default=str) for p in last_params]
        winner = Counter(keys).most_common(1)[0][0]
        best_params = json.loads(winner)
    else:
        best_params = dict(base.best_params)
    combined = StudyResult(
        strategy_id=base.strategy_id,
        symbol=",".join(s.symbol for s in studies),
        folds=[f for s in studies for f in s.folds],
        oos_sharpe=sum(s.oos_sharpe for s in studies) / n,
        oos_drawdown=min(s.oos_drawdown for s in studies),
        oos_trades=sum(s.oos_trades for s in studies),
        bh_sharpe=sum(s.bh_sharpe for s in studies) / n,
        bh_drawdown=min(s.bh_drawdown for s in studies),
        best_params=best_params,
    )
    from quantit.research.gates import evaluate_gates, evaluate_promote_gates

    combined.gate = evaluate_gates(
        oos_sharpe=combined.oos_sharpe,
        oos_drawdown=combined.oos_drawdown,
        oos_trades=combined.oos_trades,
        buy_hold_sharpe=combined.bh_sharpe,
        buy_hold_drawdown=combined.bh_drawdown,
    )
    combined.promote_gate = evaluate_promote_gates(
        oos_sharpe=combined.oos_sharpe,
        oos_drawdown=combined.oos_drawdown,
        oos_trades=combined.oos_trades,
        buy_hold_sharpe=combined.bh_sharpe,
        buy_hold_drawdown=combined.bh_drawdown,
        folds=combined.folds,
    )
    return combined


def _is_cn_symbol(symbol: str) -> bool:
    upper = symbol.strip().upper()
    return upper.endswith(".SS") or upper.endswith(".SZ") or upper.endswith(".SH")


def _load_one(loader: Any, fetch: str, start: str, end: str, attempts: int = 4) -> pd.DataFrame | None:
    import time

    last_err: Exception | None = None
    for attempt in range(attempts):
        try:
            df = loader.load(fetch, start, end)
            if df is not None and not df.empty:
                return df
        except Exception as exc:
            last_err = exc
        time.sleep(2.0 * (attempt + 1))
    if last_err is not None:
        print(f"Skip {fetch}: {last_err}")
    return None


def _load_frames(symbols: list[str], start: str, end: str) -> dict[str, pd.DataFrame]:
    from quantit.data.cn_csv import CompositeCNProvider
    from quantit.data.loader import DataLoader

    frames: dict[str, pd.DataFrame] = {}
    yahoo = DataLoader()
    cn_loader: DataLoader | None = None
    for sym in symbols:
        fetch = YAHOO_ALIASES.get(sym, sym)
        df = _load_one(yahoo, fetch, start, end)
        if df is None and _is_cn_symbol(sym):
            if cn_loader is None:
                cn_loader = DataLoader(provider=CompositeCNProvider())
            df = _load_one(cn_loader, sym, start, end)
        if df is not None:
            frames[sym] = df
    missing = [s for s in symbols if s not in frames]
    if missing:
        print("Missing after retries: " + ", ".join(missing))
    return frames


def _print_coverage(frames: dict[str, pd.DataFrame], requested_start: str) -> None:
    if not frames:
        return
    first = min(df.index.min() for df in frames.values())
    last = max(df.index.max() for df in frames.values())
    print(
        f"Loaded {len(frames)} symbols {pd.Timestamp(first).date()} → {pd.Timestamp(last).date()} "
        f"(requested start {requested_start})"
    )
    missing_early = [
        sym
        for sym, df in frames.items()
        if pd.Timestamp(df.index.min()) > pd.Timestamp(requested_start) + pd.Timedelta(days=30)
    ]
    if missing_early:
        print("Later-start names: " + ", ".join(f"{s}@{frames[s].index.min().date()}" for s in missing_early))


def _load_hk(start: str, end: str) -> tuple[dict[str, pd.DataFrame], pd.DataFrame]:
    from quantit.data.loader import DataLoader
    from quantit.data.macro import MacroLoader
    from quantit.features.regime import compute_theme_scores
    from quantit.markets.hk import all_hstech_symbols
    from quantit.policy.calendar import PolicyCalendar

    loader = DataLoader()
    ohlcv = loader.load_multi(all_hstech_symbols(), start, end, skip_missing=True)
    calendar = None
    for df in ohlcv.values():
        calendar = df.index if calendar is None else calendar.union(df.index)
    macros = MacroLoader(loader).load(start, end, calendar=calendar, skip_missing=True)
    scores = compute_theme_scores(ohlcv, macros, calendar=PolicyCalendar.load_default())
    return ohlcv, scores


def _load_cn(start: str, end: str) -> tuple[dict[str, pd.DataFrame], pd.DataFrame]:
    from quantit.data.cn_csv import CompositeCNProvider
    from quantit.data.loader import DataLoader
    from quantit.data.macro import MacroLoader
    from quantit.features.cn_regime import compute_cn_etf_scores
    from quantit.markets.cn import CN_ETF_FALLBACK, all_cn_etf_symbols
    from quantit.policy.calendar import PolicyCalendar

    symbols = list(dict.fromkeys([*all_cn_etf_symbols(), CN_ETF_FALLBACK]))
    loader = DataLoader(provider=CompositeCNProvider())
    ohlcv = loader.load_multi(symbols, start, end, skip_missing=True)
    calendar = None
    for df in ohlcv.values():
        calendar = df.index if calendar is None else calendar.union(df.index)
    macros = MacroLoader().load(start, end, calendar=calendar, skip_missing=True)
    scores = compute_cn_etf_scores(ohlcv, macros, calendar=PolicyCalendar.load_cn())
    return ohlcv, scores


def run_research(
    strategy_id: str,
    symbols: list[str] | None = None,
    start: str = "2012-01-01",
    end: str = "2024-12-31",
    train: int = 504,
    test: int = 126,
    step: int = 126,
    promote: bool = False,
    report_path: str | Path | None = None,
) -> StudyResult:
    spec = get_spec(strategy_id)
    names = traded_universe(strategy_id, symbols)
    extra: dict[str, Any] | None = None
    if spec.kind == "multi":
        extra_wf: dict[str, Any] | None = None
        if strategy_id == "cn_etf_rotation":
            ohlcv, scores = _load_cn(start, end)
            label = "CN-ETF-ROTATION"
            extra_wf = {"scores": scores}
        elif strategy_id == "hk_quality_book":
            ohlcv = _load_frames(names, start, end)
            label = "HK-QUALITY-BOOK"
        elif strategy_id == "cn_quality_book":
            from quantit.research.params import strategy_params
            if strategy_params("cn_quality_book").get("strategy_mode")=="durable_range_v2":
                raise SystemExit("The active CN book is durable_range_v2. Use scripts/research_cn_durable.py for the actual-fill, risk-evidence replay; the legacy valuation search cannot represent this mode.")
            from quantit.data.cn_quality import load_panels
            panels = load_panels()
            if not panels:
                raise SystemExit("Run python -m quantit.research.cn_quality --refresh first")
            ohlcv = {s: f.loc[start:end] for s, f in panels.items() if s in names and not f.loc[start:end].empty}
            availability = pd.concat({s: f.financial_fresh.astype(float) for s, f in ohlcv.items()}, axis=1).fillna(0).mean(axis=1)
            if availability.empty or availability.mean() < .8:
                raise SystemExit("Requested window lacks historical financial vintages; use python -m quantit.research.cn_quality to inspect coverage before interpreting returns")
            extra_wf = {"panels": panels}
            label = "CN-QUALITY-VALUE (current pool / vendor-vintage limitations)"
        else:
            ohlcv, scores = _load_hk(start, end)
            label = "HSTECH-ROTATION"
            extra_wf = {"scores": scores}
        if not ohlcv:
            raise SystemExit("No price data loaded")
        _print_coverage(ohlcv, start)
        study = walk_forward(
            strategy_id,
            ohlcv,
            symbol=label,
            train=train,
            test=test,
            step=step,
            extra=extra_wf,
        )
    else:
        frames = _load_frames(names, start, end)
        if not frames:
            raise SystemExit("No price data loaded")
        _print_coverage(frames, start)
        studies = [
            walk_forward(
                strategy_id,
                df,
                symbol=sym,
                train=train,
                test=test,
                step=step,
                extra=extra,
            )
            for sym, df in frames.items()
        ]
        study = _combine(studies)
        if len(frames) > 1:
            from quantit.research.search import buy_and_hold_metrics

            pool = buy_and_hold_metrics(frames, "POOL-EW")
            print(
                f"Pool equal-weight buy-and-hold Sharpe {float(pool.get('sharpe_ratio') or 0):.2f} | "
                f"DD {float(pool.get('max_drawdown') or 0):.2%} (full loaded window)"
            )

    dest = Path(report_path) if report_path else research_dir() / f"{strategy_id}_study.html"
    print(f"OOS Sharpe {study.oos_sharpe:.2f} vs buy-and-hold {study.bh_sharpe:.2f}")
    print(f"OOS max DD {study.oos_drawdown:.2%} vs buy-and-hold {study.bh_drawdown:.2%}")
    print(f"Report gate: {'PASS' if study.passed else 'FAIL'}")
    if study.gate and study.gate.reasons:
        for reason in study.gate.reasons:
            print(f"  - {reason}")
    promo = study.promote_gate
    print(f"Promote gate: {'PASS' if promo and promo.passed else 'FAIL'}")
    if promo and promo.reasons:
        for reason in promo.reasons:
            print(f"  - {reason}")
    by_reg = regime_summary(study)
    print(
        f"Bull-fold OOS Sharpe {by_reg['bull']:.2f} (n={int(by_reg['bull_n'])}) | "
        f"Bear-fold OOS Sharpe {by_reg['bear']:.2f} (n={int(by_reg['bear_n'])})"
    )
    skip_counts: Counter[Any] = Counter()
    scale_counts: Counter[Any] = Counter()
    for fold in study.folds:
        if "skip" in fold.params:
            skip_counts[fold.params["skip"]] += 1
        if "risk_off_scale" in fold.params:
            scale_counts[fold.params["risk_off_scale"]] += 1
    if skip_counts:
        print(f"Fold skip votes: {dict(skip_counts)}")
    if scale_counts:
        print(f"Fold risk_off_scale votes: {dict(scale_counts)}")
    print(f"Last-fold params: {study.best_params}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    render_study(study, dest)
    csv_path = dest.with_suffix(".csv")
    write_folds_csv(study, csv_path)
    print(f"Report: {dest}")
    print(f"Folds CSV: {csv_path}")
    if spec.kind != "multi" and set(names) == set(US_QUALITY):
        try:
            brk = _load_frames([US_QUALITY_BENCHMARK], start, end)
            if brk:
                from quantit.research.search import buy_and_hold_metrics

                frame = next(iter(brk.values()))
                m = buy_and_hold_metrics(frame, US_QUALITY_BENCHMARK)
                print(
                    f"{US_QUALITY_BENCHMARK} buy-and-hold Sharpe "
                    f"{float(m.get('sharpe_ratio') or 0):.2f} (reference only)"
                )
        except (SystemExit, ValueError, KeyError):
            pass
    if spec.kind != "multi" and set(names) == set(CN_QUALITY):
        try:
            hs = _load_frames([CN_QUALITY_MARKET], start, end)
            if hs:
                from quantit.research.search import buy_and_hold_metrics

                frame = next(iter(hs.values()))
                m = buy_and_hold_metrics(frame, CN_QUALITY_MARKET)
                print(
                    f"{CN_QUALITY_MARKET} buy-and-hold Sharpe "
                    f"{float(m.get('sharpe_ratio') or 0):.2f} (market contrast only)"
                )
        except (SystemExit, ValueError, KeyError):
            pass
    if promote:
        written = (
            maybe_promote(
                strategy_id,
                study.best_params,
                study.gate,
                symbols=names,
                promote_gate=study.promote_gate,
            )
            if study.gate
            else None
        )
        if written is None:
            print("Not promoted (promote gate failed, universe is not the paper pool, or strategy is baseline-only).")
        else:
            print(f"Promoted parameters: {written}")
    return study
