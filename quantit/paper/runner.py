"""Periodic paper-trading runner: execute catalog strategies against the book."""

from __future__ import annotations

import os
import json
import math
import threading
from collections.abc import Callable
from datetime import date, datetime
from typing import Any

import pandas as pd

from quantit.features.regime import scores_to_theme_weights
from quantit.markets.assets import us_option_root
from quantit.markets.hk import HSTECH_THEMES, all_hstech_symbols
from quantit.markets.cn import CN_ETF_FALLBACK, CN_ETF_THEMES, all_cn_etf_symbols
from quantit.paper.books import AUTO_DESK_BOOK_IDS, DESK_BOOK_IDS
from quantit.paper.broker import PaperBroker
from quantit.paper.models import RecoveryDay, RunnerMark, StrategyState
from quantit.markets.assets import multiplier
from quantit.paper.books import venue_of
from quantit.paper.capital import (
    HK_ETF_WATCHLIST,
    HK_WARRANT_SLOT_PCT,
    HK_WARRANT_WATCHLIST,
    PAPER_MAX_DRAWDOWN,
    US_OPTION_SLOT_PCT,
    US_SLOT_PCT,
    US_WATCHLIST,
)
from quantit.research.params import strategy_params, us_primary
from quantit.research.universes import HK_QUALITY, CN_QUALITY, US_QUALITY
from quantit.strategy.base import CASH_BUFFER
from quantit.strategy.cn_book import CNQualityBookStrategy
from quantit.strategy.hk_book import HKQualityBookStrategy, quality_name_targets, quality_sleeve
from quantit.strategy.regime import ThemeRotationStrategy, feasible_hk_weights
from quantit.strategy.signals import evaluate_signals, ma_signal, resolve_us_book_action, rsi_signal
from quantit.strategy.tsmom import coerce_vol, tsmom_size
from quantit.utils.concurrency import parallel_map


def load_hk_theme_scores() -> pd.DataFrame | None:
    """Best-effort daily HK theme scores. Returns None if macros/bars are missing."""
    from quantit.data.loader import DataLoader
    from quantit.data.macro import MacroLoader
    from quantit.features.regime import compute_theme_scores

    end = pd.Timestamp.utcnow().strftime("%Y-%m-%d")
    start = (pd.Timestamp.utcnow() - pd.Timedelta(days=420)).strftime("%Y-%m-%d")
    loader = DataLoader()
    ohlcv = loader.load_multi(all_hstech_symbols(), start, end, skip_missing=True)
    if not ohlcv:
        return None
    calendar = None
    for df in ohlcv.values():
        calendar = df.index if calendar is None else calendar.union(df.index)
    macros = MacroLoader(loader).load(start, end, calendar=calendar, skip_missing=True)
    scores = compute_theme_scores(ohlcv, macros)
    if scores is None or scores.empty:
        return None
    return scores


def load_cn_theme_scores() -> pd.DataFrame | None:
    """Best-effort daily CN industry-ETF scores. Returns None if bars are missing."""
    from quantit.data.cn_csv import CompositeCNProvider
    from quantit.data.loader import DataLoader
    from quantit.data.macro import MacroLoader
    from quantit.data.provider import FailoverProvider, YahooFinanceProvider
    from quantit.features.cn_regime import compute_cn_etf_scores
    from quantit.policy.calendar import PolicyCalendar

    end = pd.Timestamp.utcnow().strftime("%Y-%m-%d")
    start = (pd.Timestamp.utcnow() - pd.Timedelta(days=420)).strftime("%Y-%m-%d")
    symbols = list(dict.fromkeys([*all_cn_etf_symbols(), CN_ETF_FALLBACK]))
    loader = DataLoader(provider=FailoverProvider(CompositeCNProvider(), YahooFinanceProvider()))
    ohlcv = loader.load_multi(symbols, start, end, skip_missing=True)
    if not ohlcv:
        return None
    calendar = None
    for df in ohlcv.values():
        calendar = df.index if calendar is None else calendar.union(df.index)
    macros = MacroLoader().load(start, end, calendar=calendar, skip_missing=True)
    scores = compute_cn_etf_scores(ohlcv, macros, calendar=PolicyCalendar.load_cn())
    if scores is None or scores.empty:
        return None
    return scores


def _positive_int(value: object, default: int) -> int:
    try:
        parsed = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


def _non_negative_int(value: object, default: int) -> int:
    try:
        parsed = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return parsed if parsed >= 0 else default


def _unit_interval(value: object, default: float) -> float:
    if value is None:
        return default
    try:
        parsed = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if parsed != parsed or parsed < 0.0 or parsed > 1.0:
        return default
    return parsed


def _leverage(value: object, default: float) -> float:
    if value is None:
        return default
    try:
        parsed = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if parsed != parsed or parsed < 1.0:
        return default
    return parsed


def us_book_auto_enabled() -> bool:
    """True only when ``QUANTIT_US_BOOK_AUTO`` is an explicit opt-in."""
    raw = os.environ.get("QUANTIT_US_BOOK_AUTO", "").strip().lower()
    return raw in {"1", "true", "yes"}


def default_auto_books() -> set[str]:
    """Books the background loop ticks. ``us_book`` needs ``QUANTIT_US_BOOK_AUTO``."""
    wanted = set(AUTO_DESK_BOOK_IDS)
    if us_book_auto_enabled():
        wanted.add("us_book")
    return wanted


def _non_negative_float(value: object, default: float) -> float:
    if value is None:
        return default
    try:
        parsed = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if parsed != parsed or parsed < 0.0:
        return default
    return parsed


class PaperRunner:
    """Evaluate US, HK, and CN books once per session; skip tiny size changes."""

    def __init__(
        self,
        broker: PaperBroker,
        us_watch: tuple[str, ...] = US_WATCHLIST,
        hk_etfs: tuple[str, ...] = HK_ETF_WATCHLIST,
        hk_warrants: tuple[str, ...] = HK_WARRANT_WATCHLIST,
        hk_scores: pd.DataFrame | None = None,
        hk_score_loader: Callable[[], pd.DataFrame | None] | None = None,
        cn_scores: pd.DataFrame | None = None,
        cn_score_loader: Callable[[], pd.DataFrame | None] | None = None,
        us_option_picker: Callable[[str, float, date], str | None] | None = None,
        interval_sec: int = 60,
        eval_interval_sec: float = 0.0,
        recovery_mode: bool = False,
    ) -> None:
        self.broker = broker
        self.us_watch = us_watch
        self.hk_etfs = hk_etfs
        self.hk_warrants = hk_warrants
        self.hk_scores = hk_scores
        self.hk_score_loader = hk_score_loader
        self.cn_scores = cn_scores
        self.cn_score_loader = cn_score_loader
        self.us_option_picker = us_option_picker
        self.interval_sec = interval_sec
        # Minimum seconds between per-symbol live evaluations (0 disables the
        # throttle). Daily signals only change when a session closes, so polling
        # quote APIs every tick burns free data sources (Yahoo 429, Eastmoney IP
        # bans) for no benefit.
        self.eval_interval_sec = eval_interval_sec
        self.recovery_mode = recovery_mode
        self.running = False
        self.last_tick: datetime | None = None
        self.last_error: str | None = None
        self.actions: list[dict[str, Any]] = []
        self._last_eval: dict[tuple[str, str], datetime] = {}
        # Serializes tick() so the background loop and manual/desk ticks cannot
        # interleave on the shared broker session (which caused duplicate orders).
        self._tick_lock = threading.Lock()
        self.book_status: dict[str, dict[str, Any]] = {}
        self._lifecycle_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def _due(self, market: str, symbol: str, now: datetime, force: bool) -> bool:
        """Throttle live re-evaluations of ``symbol`` unless forced or not configured."""
        if force or self.eval_interval_sec <= 0:
            return True
        last = self._last_eval.get((market, symbol))
        if last is None:
            return True
        return (now - last).total_seconds() >= self.eval_interval_sec

    def _note_eval(self, market: str, symbol: str, now: datetime) -> None:
        self._last_eval[(market, symbol)] = now

    def snapshot(self) -> dict[str, Any]:
        from quantit.markets.assets import allowed_list
        from quantit.paper.capital import PAPER_CASH

        cash = {a.market_id: a.cash for a in self.broker.list_accounts()}
        def recovery_status():
            latest = {}
            for row in self.broker.session.query(RecoveryDay).order_by(RecoveryDay.day).all():
                latest[row.market_id] = {
                    "day": row.day, "status": row.status, "detail": row.detail, "equity": row.equity,
                }
            return latest
        return {
            "running": self.running,
            "interval_sec": self.interval_sec,
            "last_tick": self.last_tick.isoformat() if self.last_tick else None,
            "last_error": self.last_error,
            "seed_cash": PAPER_CASH,
            "cash": cash,
            "allowed": {mid: allowed_list(mid) for mid in DESK_BOOK_IDS},
            "watchlists": {
                "us": list(self.us_watch),
                "us_book": list(US_QUALITY) if self._us_is_quality_watch() else [],
                "hk": list(HK_QUALITY),
                "hk_theme": list(all_hstech_symbols()) + list(self.hk_etfs),
                "hk_warrants": list(self.hk_warrants),
                "cn": list(self._cn_active_universe()),
                "cn_etf": list(all_cn_etf_symbols()) + [CN_ETF_FALLBACK],
            },
            "actions": list(reversed(self.actions[-40:])),
            "books": dict(self.book_status),
            "auto_books": sorted(default_auto_books()),
            "recovery": self.broker._guarded(recovery_status),
        }

    def start_background(self) -> None:
        with self._lifecycle_lock:
            if self.running:
                return
            self.running = True
            self._stop = threading.Event()
            self._thread = threading.Thread(target=self._loop, args=(self._stop,), name="quantit-paper-runner", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lifecycle_lock:
            self.running = False
            self._stop.set()

    def _loop(self, stop: threading.Event) -> None:
        try:
            while not stop.is_set():
                try:
                    self.tick()
                except Exception as exc:
                    # A transient orchestration/database failure must not silently
                    # kill the thread while the API still advertises running=True.
                    self.last_error = f"Runner tick failed: {exc}"
                if stop.wait(self.interval_sec):
                    break
        finally:
            with self._lifecycle_lock:
                if self._stop is stop:
                    self.running = False

    def tick(
        self,
        *,
        markets: tuple[str, ...] | None = None,
        force: bool = False,
    ) -> list[dict[str, Any]]:
        """One evaluation pass. Safe to call from tests without the background thread.

        ``markets`` limits which books run. Default (background loop / desk Run now):
        every auto desk book except ``cl``. MA/RSI ``us_book`` is excluded unless
        ``QUANTIT_US_BOOK_AUTO`` is ``1``/``true``/``yes``. Explicit ``markets=`` that
        includes ``us_book`` still runs that sleeve for manual testing.
        ``force`` skips today's already-acted marks so a desk can pull a sleeve again
        the same day. It never bypasses an incomplete historical recovery.
        """
        wanted = set(markets) if markets is not None else default_auto_books()
        unknown = wanted - set(DESK_BOOK_IDS) - {"cl"}
        if unknown:
            raise ValueError(f"Unknown paper books: {sorted(unknown)}")
        wanted.discard("cl")
        produced: list[dict[str, Any]] = []
        with self._tick_lock:
            jobs = {
                "us": (self._tick_us,),
                "us_book": (self._tick_us_book,) if self._us_is_quality_watch() else (),
                "hk": (self._tick_hk_quality,),
                "hk_theme": (self._tick_hk_theme, self._tick_hk_warrants),
                "cn": (self._tick_cn_quality,),
                "cn_etf": (self._tick_cn_etf,),
            }
            def run_book(book: str) -> list[dict[str, Any]]:
                rows: list[dict[str, Any]] = []
                blocked = self.broker._guarded(lambda: self.broker.session.query(RecoveryDay).filter(
                    RecoveryDay.market_id == book, RecoveryDay.status != "complete",
                ).first())
                if blocked is not None and not self.recovery_mode:
                    self.book_status[book] = {
                        "state": "blocked", "last_tick": self.broker.now().isoformat(),
                        "error": f"Historical recovery {blocked.day}: {blocked.detail}", "orders": 0,
                    }
                    return rows
                self.book_status[book] = {"state": "evaluating", "last_tick": self.broker.now().isoformat()}
                errors = []
                for job in jobs[book]:
                    try:
                        rows.extend(job(force=force))
                    except Exception as exc:
                        errors.append(str(exc))
                self.book_status[book] = {
                    **self.book_status.get(book, {}),
                    "state": "error" if errors else "evaluated",
                    "last_tick": self.broker.now().isoformat(),
                    "orders": len(rows), "error": "; ".join(errors) or None,
                }
                return rows

            for rows in parallel_map(run_book, [b for b in DESK_BOOK_IDS if b in wanted], max_workers=6):
                produced.extend(rows)
            errors = [f"{b}: {s['error']}" for b, s in self.book_status.items() if s.get("error")]
            self.last_error = "\n".join(errors) or None
            self.last_tick = self.broker.now()
        return produced

    def _today(self) -> date:
        return self.broker.now().date()

    def _already(self, market: str, symbol: str) -> bool:
        return self._marked_on(market, symbol, self._today())

    def _marked_on(self, market: str, symbol: str, day: date) -> bool:
        return self.broker._guarded(lambda: self.broker.session.get(
            RunnerMark, (market, symbol, day.isoformat())
        ) is not None)

    def _mark(self, market: str, symbol: str, day: date | None = None) -> None:
        day = day or self._today()
        def save() -> None:
            self.broker.session.merge(RunnerMark(market_id=market, symbol=symbol, day=day.isoformat()))
            self.broker.session.commit()
        self.broker._guarded(save, retry=False)

    def _record(self, order, extra: str = "") -> dict[str, Any]:
        row = {
            "time": (order.fill_time or order.created_at).isoformat() if order.created_at else None,
            "market_id": order.market_id,
            "symbol": order.symbol,
            "side": order.side,
            "quantity": order.quantity,
            "status": order.status,
            "rationale": extra or order.rationale,
            "reject_reason": order.reject_reason,
        }
        self.actions.append(row)
        if len(self.actions) > 200:
            self.actions = self.actions[-200:]
        return row

    def _us_is_quality_watch(self) -> bool:
        return bool(self.us_watch) and set(self.us_watch) == set(US_QUALITY)

    def _bars_map(self, adapter, symbols, start, end) -> dict[str, pd.DataFrame]:
        """Fetch daily bars for ``symbols`` concurrently, dropping failures."""
        def one(sym: str) -> pd.DataFrame | None:
            try:
                bars = adapter.fetch_bars(sym, "1d", start, end)
            except (ValueError, KeyError):
                return None
            return bars if bars is not None and not bars.empty else None

        out: dict[str, pd.DataFrame] = {}
        for sym, bars in zip(symbols, parallel_map(one, symbols)):
            if bars is not None:
                out[sym] = bars
        return out

    def _quotes_map(self, adapter, symbols) -> dict[str, float]:
        """Fetch last quotes for ``symbols`` concurrently; map to positive last prices."""
        def one(sym: str) -> float | None:
            try:
                q = adapter.fetch_quote(sym)
            except (ValueError, KeyError):
                return None
            return q.last if math.isfinite(q.last) and q.last > 0 else None

        out: dict[str, float] = {}
        for sym, price in zip(symbols, parallel_map(one, symbols)):
            if price is not None:
                out[sym] = price
        return out

    def _book_prices(self, adapter, symbols, book: str) -> dict[str, float]:
        held = {p.symbol for p in self.broker.list_positions(book)}
        prices = self._quotes_map(adapter, sorted(set(symbols) | held))
        if held - set(prices):
            raise ValueError(f"Cannot value held positions: {sorted(held - set(prices))}")
        return prices

    def _tick_us(self, force: bool = False) -> list[dict[str, Any]]:
        if not self.us_watch:
            return []
        if self._us_is_quality_watch():
            return self._tick_us_quality(force=force)
        return self._tick_us_single(force=force)

    def _tick_us_single(self, force: bool = False) -> list[dict[str, Any]]:
        adapter = self.broker.adapter_for("us")
        end = pd.Timestamp(self.broker.now())
        start = end - pd.Timedelta(days=400)
        out: list[dict[str, Any]] = []
        for symbol in self.us_watch:
            if self._already("us", symbol):
                continue
            now = self.broker.now()
            if not self._due("us", symbol, now, force):
                continue
            self._note_eval("us", symbol, now)
            try:
                bars = adapter.fetch_bars(symbol, "1d", start, end)
            except (ValueError, KeyError):
                continue
            bundle = evaluate_signals("us", symbol, bars)
            primary = us_primary()
            if primary == "tsmom":
                book = next((s for s in bundle["signals"] if s.get("strategy_id") == "tsmom"), None)
            else:
                book = next((s for s in bundle["signals"] if s.get("strategy_id") == "us_book"), None)
            if book is None:
                continue
            if book["action"] not in {"buy", "sell"}:
                continue
            held = self.broker.get_position("us", symbol)
            qty_held = held.quantity if held is not None else 0
            why = book["reason"]
            if book["action"] == "sell":
                if qty_held > 0:
                    if primary == "tsmom":
                        last = float(bars["close"].iloc[-1])
                        values = book.get("values") or {}
                        scale = float(values.get("risk_off_scale") if values.get("risk_off_scale") is not None else 0.3)
                        if last > 0 and scale > 0:
                            vol = coerce_vol(values.get("realized_vol"), 0.15)
                            target_vol = coerce_vol(values.get("target_vol"), 0.15)
                            account = self.broker.get_account("us")
                            equity = account.cash + last * qty_held
                            full = tsmom_size(
                                equity=equity,
                                price=last,
                                realized_vol=vol,
                                target_vol=target_vol,
                                vol_floor=0.05,
                                max_position_pct=US_SLOT_PCT,
                            )
                            target = int(scale * full)
                            cut = qty_held - target
                            if cut > 0:
                                order = self.broker.place_order("us", symbol, "sell", cut, rationale=why)
                                out.append(self._record(order, why))
                        else:
                            order = self.broker.place_order("us", symbol, "sell", qty_held, rationale=why)
                            out.append(self._record(order, why))
                    else:
                        order = self.broker.place_order("us", symbol, "sell", qty_held, rationale=why)
                        out.append(self._record(order, why))
                out.extend(self._close_us_options(symbol, why))
                self._mark("us", symbol)
                continue
            if book["action"] == "buy":
                if self._us_drawdown_breached():
                    continue
                if qty_held == 0:
                    last = float(bars["close"].iloc[-1])
                    if last <= 0:
                        continue
                    account = self.broker.get_account("us")
                    if primary == "tsmom":
                        values = book.get("values") or {}
                        vol = coerce_vol(values.get("realized_vol"), 0.15)
                        target_vol = coerce_vol(values.get("target_vol"), 0.15)
                        equity = account.cash + last * qty_held
                        qty = tsmom_size(
                            equity=equity,
                            price=last,
                            realized_vol=vol,
                            target_vol=target_vol,
                            vol_floor=0.05,
                            max_position_pct=US_SLOT_PCT,
                        )
                    else:
                        budget = min(account.cash * 0.95, account.initial_cash * US_SLOT_PCT)
                        qty = int(budget / last)
                    if qty > 0:
                        order = self.broker.place_order("us", symbol, "buy", qty, rationale=why)
                        out.append(self._record(order, why))
                out.extend(self._open_us_call(symbol, float(bars["close"].iloc[-1]), why))
                self._mark("us", symbol)
        return out

    def _tick_us_quality(self, force: bool = False) -> list[dict[str, Any]]:
        if not force and self._already("us", "US-QUALITY-BOOK"):
            return []
        now = self.broker.now()
        if not self._due("us", "US-QUALITY-BOOK", now, force):
            return []
        self._note_eval("us", "US-QUALITY-BOOK", now)
        adapter = self.broker.adapter_for("us")
        end = pd.Timestamp(self.broker.now())
        start = end - pd.Timedelta(days=500)
        ohlcv = self._bars_map(adapter, US_QUALITY, start, end)
        calendar = None
        for bars in ohlcv.values():
            calendar = bars.index if calendar is None else calendar.union(bars.index)
        if not ohlcv or calendar is None:
            return []
        calendar = pd.DatetimeIndex(calendar).normalize().sort_values().unique()
        ts = pd.Timestamp(self.broker.now()).normalize()
        asof = calendar[calendar <= ts]
        if asof.empty:
            return []
        session = asof[-1]
        if not force and self._marked_on("us", "US-QUALITY-BOOK", session.date()):
            return []
        cfg = strategy_params("tsmom")
        defaults = HKQualityBookStrategy()
        frac, mom_val = self._quality_sleeve(ohlcv, cfg, defaults, session)
        prices = self._book_prices(adapter, US_QUALITY, "us")
        quoted = [s for s in US_QUALITY if s in prices]
        target = self._quality_targets(ohlcv, quoted, frac, cfg, defaults, session)
        account = self.broker.get_account("us")
        equity = account.cash
        for pos in self.broker.list_positions("us"):
            if us_option_root(pos.symbol):
                continue
            px = prices.get(pos.symbol)
            if px:
                equity += px * pos.quantity
        lot_sizes = {sym: adapter.lot_size(sym) for sym in set(prices) | set(target)}
        target = feasible_hk_weights(target, prices, equity, lot_sizes, fallback="")
        if mom_val is None:
            why = f"US quality basket TSMOM rebalance {session.date()} (momentum unavailable)"
        else:
            why = (
                f"US quality basket TSMOM rebalance {session.date()} "
                f"(mom={mom_val:.2%} invested={frac:.0%})"
            )
        orders = self._rebalance_hk(
            target,
            prices,
            session,
            turnover_band=float(cfg.get("turnover_band", defaults.turnover_band)),
            force=force,
            market_id="us",
            why=why,
            allow_buys=not self._drawdown_breached("us"),
        )
        self._mark("us", "US-QUALITY-BOOK", session.date())
        return orders

    def _tick_us_book(self, force: bool = False) -> list[dict[str, Any]]:
        adapter = self.broker.adapter_for("us_book")
        end = pd.Timestamp(self.broker.now())
        start = end - pd.Timedelta(days=400)
        now = self.broker.now()
        symbols = [
            s for s in US_QUALITY
            if (force or not self._already("us_book", s)) and self._due("us_book", s, now, force)
        ]
        bars_by_symbol = self._bars_map(adapter, symbols, start, end)
        out: list[dict[str, Any]] = []
        for symbol in symbols:
            self._note_eval("us_book", symbol, now)
            bars = bars_by_symbol.get(symbol)
            if bars is None:
                continue
            book = resolve_us_book_action(ma_signal(bars), rsi_signal(bars))
            if book["action"] not in {"buy", "sell"}:
                continue
            held = self.broker.get_position("us_book", symbol)
            qty_held = held.quantity if held is not None else 0
            why = book["reason"]
            if book["action"] == "sell":
                if qty_held > 0:
                    order = self.broker.place_order("us_book", symbol, "sell", qty_held, rationale=why)
                    out.append(self._record(order, why))
                out.extend(self._close_us_options(symbol, why, book_id="us_book"))
                self._mark("us_book", symbol)
                continue
            if book["action"] == "buy":
                if self._drawdown_breached("us_book"):
                    continue
                if qty_held == 0:
                    last = float(bars["close"].iloc[-1])
                    if last <= 0:
                        continue
                    account = self.broker.get_account("us_book")
                    budget = min(account.cash * 0.95, account.initial_cash * US_SLOT_PCT)
                    qty = int(budget / last)
                    if qty > 0:
                        order = self.broker.place_order("us_book", symbol, "buy", qty, rationale=why)
                        out.append(self._record(order, why))
                out.extend(
                    self._open_us_call(
                        symbol, float(bars["close"].iloc[-1]), why, book_id="us_book"
                    )
                )
                self._mark("us_book", symbol)
        return out

    def _us_options_on(self, underlying: str, book_id: str = "us") -> list:
        root = underlying.strip().upper()
        return [
            p
            for p in self.broker.list_positions(book_id)
            if us_option_root(p.symbol) == root
        ]

    def _close_us_options(self, underlying: str, why: str, book_id: str = "us") -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for pos in self._us_options_on(underlying, book_id=book_id):
            if pos.quantity <= 0:
                continue
            order = self.broker.place_order(
                book_id, pos.symbol, "sell", pos.quantity, rationale=f"Close overlay: {why}"
            )
            out.append(self._record(order, why))
        return out

    def _open_us_call(
        self, underlying: str, spot: float, why: str, book_id: str = "us"
    ) -> list[dict[str, Any]]:
        if self.us_option_picker is None or spot <= 0:
            return []
        if self._us_options_on(underlying, book_id=book_id):
            return []
        try:
            occ = self.us_option_picker(underlying, spot, self._today())
        except Exception:
            return []
        if not occ:
            return []
        try:
            quote = self.broker.adapter_for(book_id).fetch_quote(occ)
            last = float(quote.last)
        except (ValueError, KeyError):
            return []
        if last <= 0:
            return []
        account = self.broker.get_account(book_id)
        budget = min(account.cash * 0.90, account.initial_cash * US_OPTION_SLOT_PCT)
        qty = int(budget / (last * 100))
        if qty <= 0:
            qty = 1
        cost = last * 1.001 * 100 * qty
        if cost > account.cash:
            return []
        order = self.broker.place_order(
            book_id, occ, "buy", qty, rationale=f"ATM call overlay on {underlying}: {why}"
        )
        return [self._record(order, why)]

    def _drawdown_breached(self, market_id: str) -> bool:
        account = self.broker.get_account(market_id)
        if account.initial_cash <= 0:
            return False
        adapter = self.broker.adapter_for(market_id)
        equity = account.cash
        for pos in self.broker.list_positions(market_id):
            try:
                last = adapter.fetch_quote(pos.symbol).last
            except (ValueError, KeyError):
                last = pos.avg_cost
            equity += last * pos.quantity * multiplier(venue_of(market_id), pos.symbol)
        return equity < account.initial_cash * (1.0 - PAPER_MAX_DRAWDOWN)

    def _us_drawdown_breached(self) -> bool:
        return self._drawdown_breached("us")

    def _tick_hk_warrants(self, force: bool = False) -> list[dict[str, Any]]:
        adapter = self.broker.adapter_for("hk_theme")
        end = pd.Timestamp(self.broker.now())
        start = end - pd.Timedelta(days=400)
        now = self.broker.now()
        symbols = [
            s for s in self.hk_warrants
            if (force or not self._already("hk_theme", s)) and self._due("hk_theme", s, now, force)
        ]
        bars_by_symbol = self._bars_map(adapter, symbols, start, end)
        out: list[dict[str, Any]] = []
        for symbol in symbols:
            self._note_eval("hk_theme", symbol, now)
            bars = bars_by_symbol.get(symbol)
            if bars is None:
                continue
            book = resolve_us_book_action(ma_signal(bars), rsi_signal(bars))
            if book["action"] not in {"buy", "sell"}:
                continue
            held = self.broker.get_position("hk_theme", symbol)
            qty_held = held.quantity if held is not None else 0
            why = f"HK warrant/CBBC: {book['reason']}"
            if book["action"] == "sell" and qty_held > 0:
                order = self.broker.place_order("hk_theme", symbol, "sell", qty_held, rationale=why)
                self._mark("hk_theme", symbol)
                out.append(self._record(order, why))
                continue
            if book["action"] == "buy" and qty_held == 0:
                last = float(bars["close"].iloc[-1])
                if last <= 0:
                    continue
                account = self.broker.get_account("hk_theme")
                budget = min(account.cash * 0.90, account.initial_cash * HK_WARRANT_SLOT_PCT)
                qty = int(budget / last)
                lot = adapter.lot_size(symbol)
                if lot > 1:
                    qty = (qty // lot) * lot
                if qty <= 0:
                    continue
                order = self.broker.place_order("hk_theme", symbol, "buy", qty, rationale=why)
                self._mark("hk_theme", symbol)
                out.append(self._record(order, why))
        return out

    def _tick_hk_theme(self, force: bool = False) -> list[dict[str, Any]]:
        if not force and self._already("hk_theme", "HSTECH-ROTATION"):
            return []
        now = self.broker.now()
        if not self._due("hk_theme", "HSTECH-ROTATION", now, force):
            return []
        self._note_eval("hk_theme", "HSTECH-ROTATION", now)

        adapter = self.broker.adapter_for("hk_theme")
        end = pd.Timestamp(self.broker.now())
        start = end - pd.Timedelta(days=400)
        try:
            calendar_bars = adapter.fetch_bars("0700.HK", "1d", start, end)
        except (ValueError, KeyError):
            return []
        calendar = pd.DatetimeIndex(calendar_bars.index).normalize()
        ts = pd.Timestamp(self.broker.now()).normalize()
        if calendar.empty:
            return []
        # Use last available session on/before now.
        asof = calendar[calendar <= ts]
        if asof.empty:
            return []
        session = asof[-1]
        if not force and self._marked_on("hk_theme", "HSTECH-ROTATION", session.date()):
            return []

        scores = self.hk_scores
        if scores is None and self.hk_score_loader is not None:
            try:
                scores = self.hk_score_loader()
            except Exception as exc:
                raise ValueError(f"HK scores: {exc}") from exc
        if scores is None or scores.empty:
            raise ValueError("HK theme scores unavailable")

        row = scores.asof(session)
        if row is None or not isinstance(row, pd.Series) or row.isna().all():
            return []
        theme_scores = {k: float(v) for k, v in row.items() if k in HSTECH_THEMES}
        if not theme_scores:
            return []
        hk_cfg = strategy_params("theme_rotation")
        strat = ThemeRotationStrategy(
            scores=scores,
            cash_threshold=float(hk_cfg.get("cash_threshold", -0.5)),
            risk_off_invested=float(hk_cfg.get("risk_off_invested", 0.40)),
            equal_weight_band=float(hk_cfg.get("equal_weight_band", 0.25)),
            turnover_band=float(hk_cfg.get("turnover_band", 0.02)),
        )
        theme_w = scores_to_theme_weights(
            theme_scores,
            cash_threshold=strat.cash_threshold,
            risk_off_invested=strat.risk_off_invested,
            equal_weight_band=strat.equal_weight_band,
        )
        members = list(all_hstech_symbols()) + list(self.hk_etfs)
        prices = self._book_prices(adapter, members, "hk_theme")
        target = strat._expand_to_symbols(theme_w, prices)
        account = self.broker.get_account("hk_theme")
        equity = account.cash
        for pos in self.broker.list_positions("hk_theme"):
            px = prices.get(pos.symbol)
            if px:
                equity += px * pos.quantity
        lot_sizes = {sym: adapter.lot_size(sym) for sym in set(prices) | set(target)}
        target = feasible_hk_weights(target, prices, equity, lot_sizes)
        orders = self._rebalance_hk(
            target,
            prices,
            session,
            turnover_band=strat.turnover_band,
            force=force,
            market_id="hk_theme",
        )
        self._mark("hk_theme", "HSTECH-ROTATION", session.date())
        return orders

    def _tick_hk_quality(self, force: bool = False) -> list[dict[str, Any]]:
        if not force and self._already("hk", "HK-QUALITY-BOOK"):
            return []
        now = self.broker.now()
        if not self._due("hk", "HK-QUALITY-BOOK", now, force):
            return []
        self._note_eval("hk", "HK-QUALITY-BOOK", now)
        adapter = self.broker.adapter_for("hk")
        end = pd.Timestamp(self.broker.now())
        start = end - pd.Timedelta(days=500)
        ohlcv = self._bars_map(adapter, HK_QUALITY, start, end)
        calendar = None
        for bars in ohlcv.values():
            calendar = bars.index if calendar is None else calendar.union(bars.index)
        if not ohlcv or calendar is None:
            return []
        calendar = pd.DatetimeIndex(calendar).normalize().sort_values().unique()
        ts = pd.Timestamp(self.broker.now()).normalize()
        asof = calendar[calendar <= ts]
        if asof.empty:
            return []
        session = asof[-1]
        if not force and self._marked_on("hk", "HK-QUALITY-BOOK", session.date()):
            return []
        cfg = strategy_params("hk_quality_book")
        defaults = HKQualityBookStrategy()
        frac, mom_val = self._quality_sleeve(ohlcv, cfg, defaults, session)
        prices = self._book_prices(adapter, HK_QUALITY, "hk")
        quoted = [s for s in HK_QUALITY if s in prices]
        target = self._quality_targets(ohlcv, quoted, frac, cfg, defaults, session)
        account = self.broker.get_account("hk")
        equity = account.cash
        for pos in self.broker.list_positions("hk"):
            px = prices.get(pos.symbol)
            if px:
                equity += px * pos.quantity
        lot_sizes = {sym: adapter.lot_size(sym) for sym in set(prices) | set(target)}
        target = feasible_hk_weights(target, prices, equity, lot_sizes, fallback="")
        if mom_val is None:
            why = f"HK quality basket TSMOM rebalance {session.date()} (momentum unavailable)"
        else:
            why = (
                f"HK quality basket TSMOM rebalance {session.date()} "
                f"(mom={mom_val:.2%} invested={frac:.0%})"
            )
        orders = self._rebalance_hk(
            target,
            prices,
            session,
            turnover_band=float(cfg.get("turnover_band", defaults.turnover_band)),
            force=force,
            why=why,
            allow_buys=not self._drawdown_breached("hk"),
        )
        self._mark("hk", "HK-QUALITY-BOOK", session.date())
        return orders

    def _tick_cn_etf(self, force: bool = False) -> list[dict[str, Any]]:
        if not force and self._already("cn_etf", "CN-ETF-ROTATION"):
            return []
        now = self.broker.now()
        if not self._due("cn_etf", "CN-ETF-ROTATION", now, force):
            return []
        self._note_eval("cn_etf", "CN-ETF-ROTATION", now)

        adapter = self.broker.adapter_for("cn_etf")
        end = pd.Timestamp(self.broker.now())
        start = end - pd.Timedelta(days=400)
        try:
            calendar_bars = adapter.fetch_bars(CN_ETF_FALLBACK, "1d", start, end)
        except (ValueError, KeyError):
            return []
        calendar = pd.DatetimeIndex(calendar_bars.index).normalize()
        ts = pd.Timestamp(self.broker.now()).normalize()
        if calendar.empty:
            return []
        asof = calendar[calendar <= ts]
        if asof.empty:
            return []
        session = asof[-1]
        if not force and self._marked_on("cn_etf", "CN-ETF-ROTATION", session.date()):
            return []

        scores = self.cn_scores
        if scores is None and self.cn_score_loader is not None:
            try:
                scores = self.cn_score_loader()
            except Exception as exc:
                raise ValueError(f"CN scores: {exc}") from exc
        if scores is None or scores.empty:
            raise ValueError("CN theme scores unavailable")

        row = scores.asof(session)
        if row is None or not isinstance(row, pd.Series) or row.isna().all():
            return []
        theme_scores = {k: float(v) for k, v in row.items() if k in CN_ETF_THEMES}
        if not theme_scores:
            return []
        cn_cfg = strategy_params("cn_etf_rotation")
        strat = ThemeRotationStrategy(
            scores=scores,
            themes=CN_ETF_THEMES,
            cash_threshold=float(cn_cfg.get("cash_threshold", -0.5)),
            risk_off_invested=float(cn_cfg.get("risk_off_invested", 0.40)),
            equal_weight_band=float(cn_cfg.get("equal_weight_band", 0.25)),
            turnover_band=float(cn_cfg.get("turnover_band", 0.02)),
        )
        theme_w = scores_to_theme_weights(
            theme_scores,
            cash_threshold=strat.cash_threshold,
            risk_off_invested=strat.risk_off_invested,
            equal_weight_band=strat.equal_weight_band,
        )
        members = list(all_cn_etf_symbols()) + [CN_ETF_FALLBACK]
        prices = self._book_prices(adapter, members, "cn_etf")
        target = strat._expand_to_symbols(theme_w, prices)
        account = self.broker.get_account("cn_etf")
        equity = account.cash
        for pos in self.broker.list_positions("cn_etf"):
            px = prices.get(pos.symbol)
            if px:
                equity += px * pos.quantity
        lot_sizes = {sym: adapter.lot_size(sym) for sym in set(prices) | set(target)}
        target = feasible_hk_weights(
            target, prices, equity, lot_sizes, fallback=CN_ETF_FALLBACK
        )
        orders = self._rebalance_hk(
            target,
            prices,
            session,
            turnover_band=strat.turnover_band,
            force=force,
            market_id="cn_etf",
            why=f"CN ETF theme rotation rebalance {session.date()}",
        )
        self._mark("cn_etf", "CN-ETF-ROTATION", session.date())
        return orders

    def _tick_cn_quality(self, force: bool = False) -> list[dict[str, Any]]:
        if strategy_params("cn_quality_book").get("strategy_mode")=="durable_range_v2":
            return self._tick_cn_durable(force)
        from quantit.data.cn_quality import load_panels, data_root, refresh
        from quantit.strategy.cn_book import VERSION, config_params
        from zoneinfo import ZoneInfo

        marker = "CN-QUALITY-VALUE-V1"
        if not force and self._already("cn", marker):
            return []
        if not force and not self._due("cn", marker, self.broker.now(), force):
            return []
        self._note_eval("cn", marker, self.broker.now())
        panels = load_panels()
        now = pd.Timestamp(self.broker.now())
        local = now.tz_localize("UTC") if now.tzinfo is None else now
        local = local.tz_convert("Asia/Shanghai")
        cutoff = local.tz_localize(None).normalize()
        if local.hour < 15:
            cutoff -= pd.Timedelta(days=1)
        # Historical replay is offline; live refresh only on current wall-clock day.
        today = pd.Timestamp.now(tz="Asia/Shanghai").date()
        if local.date() == today:
            root = data_root()
            pointer = root / "current.json"
            info = json.loads(pointer.read_text()) if pointer.exists() else {}
            attempted = root / "refresh-attempt.json"
            last_attempt = json.loads(attempted.read_text()).get("day") if attempted.exists() else None
            if info.get("fetched_at", "")[:10] != str(today) and last_attempt != str(today):
                from quantit.data.cn_quality import atomic_json
                atomic_json(attempted, {"day": str(today)})
                refresh(end=str(cutoff.date()))
                panels = load_panels()
        session = max((f.index[f.index <= cutoff].max() for f in panels.values()
                       if len(f.index[f.index <= cutoff])), default=None)
        if session is None or (cutoff - session).days > 7:
            raise ValueError("CN quality value: missing/stale financial-price snapshot; run python -m quantit.research.cn_quality --refresh")
        if not force and self._marked_on("cn", marker, session.date()):
            return []
        cfg = config_params(strategy_params("cn_quality_book"))
        strategy = CNQualityBookStrategy(**cfg)
        adapter = self.broker.adapter_for("cn")
        prices = self._book_prices(adapter, CN_QUALITY, "cn")
        account = self.broker.get_account("cn")
        positions = self.broker.list_positions("cn")
        missing = {p.symbol for p in positions if p.quantity > 0} - set(prices)
        if missing:
            raise ValueError(f"Cannot value CN held positions: {sorted(missing)}")
        equity = account.cash + sum(p.quantity * prices.get(p.symbol, 0) for p in positions)
        held = {p.symbol: p.quantity * prices[p.symbol] / equity for p in positions if p.quantity > 0} if equity > 0 else {}
        row = self.broker.session.get(StrategyState, ("cn", VERSION))
        state = json.loads(row.payload) if row else {}
        target, state, diagnostics = strategy.evaluate(panels, session, held, state)
        # Quote gaps cannot force implicit sells or allocate a missing name's weight elsewhere.
        for symbol in set(target) - set(prices):
            target.pop(symbol)
        changes = "; ".join(f"{s}: {d['reason']}" for s, d in diagnostics.items() if d["action"] in {"add", "reduce", "exit"})
        orders = self._rebalance_hk(target, prices, session, turnover_band=strategy.turnover_band,
            force=force, market_id="cn", why=f"CN quality value v1 {session.date()}; {changes or 'hold/cash'}",
            allow_buys=not self._drawdown_breached("cn"),
            trade_symbols={s for s, d in diagnostics.items() if d["action"] in {"add", "reduce", "exit"}})
        self.broker.session.merge(StrategyState(market_id="cn", strategy_id=VERSION,
            payload=json.dumps(state, ensure_ascii=False, allow_nan=False)))
        self.broker.session.commit()
        self._mark("cn", marker, session.date())
        self.book_status.setdefault("cn", {})["quality_diagnostics"] = diagnostics
        return orders

    @staticmethod
    def _cn_active_universe():
        if strategy_params("cn_quality_book").get("strategy_mode")=="durable_range_v2":
            from quantit.data.cn_durable_pool import DURABLE_CANDIDATES
            return tuple(DURABLE_CANDIDATES)
        return CN_QUALITY

    def _tick_cn_durable(self, force=False):
        from quantit.data.cn_durable import VERSION, load_snapshot, request_refresh
        from quantit.strategy.cn_durable import CNDurableSwingStrategy, live_execution_context
        marker="CN-DURABLE-RANGE-V2"
        if not force and not self._due("cn",marker,self.broker.now(),force):return []
        self._note_eval("cn",marker,self.broker.now())
        local=pd.Timestamp(self.broker.now())
        local=(local.tz_localize("UTC") if local.tzinfo is None else local).tz_convert("Asia/Shanghai")
        cutoff=local.tz_localize(None).normalize()-pd.Timedelta(days=int(local.hour<15))
        today=pd.Timestamp.now(tz="Asia/Shanghai").date()
        if local.date()==today:request_refresh(cutoff,today)
        panels,manifest=load_snapshot()
        session=max((f.index[f.index<=cutoff].max() for f in panels.values() if len(f.index[f.index<=cutoff])),default=None)
        if session is None or (cutoff-session).days>7:
            raise ValueError("经营韧性池行情快照缺失或过期；检查 cn_durable/refresh.log")
        strategy=CNDurableSwingStrategy(**strategy_params("cn_quality_book"))
        strategy.set_execution_context({"equity":1_000_000.,"positions":{}})
        _,_,preview=strategy.evaluate(panels,session,{})
        candidates=[s for s,d in preview.items() if d["action"]=="add"]
        prices=self._book_prices(self.broker.adapter_for("cn"),candidates,"cn")
        positions=self.broker.list_positions("cn")
        equity=self.broker.get_account("cn").cash+sum(p.quantity*prices[p.symbol] for p in positions if p.quantity>0)
        if equity<=0:return []
        held={p.symbol:p.quantity*prices[p.symbol]/equity for p in positions if p.quantity>0}
        context=live_execution_context(positions,self.broker.list_trades("cn"),prices,equity)
        strategy.set_execution_context(context)
        saved=self.broker.session.get(StrategyState,("cn",VERSION))
        target,state,diagnostics=strategy.evaluate(panels,session,held,json.loads(saved.payload) if saved else {})
        already=self._marked_on("cn",marker,session.date())
        fetched=pd.Timestamp(manifest.get("fetched_at","1900-01-01"))
        evidence_stale=(local.tz_localize(None)-fetched.tz_localize(None)).days>3
        for symbol,detail in diagnostics.items():
            # Repeated ticks may reduce risk, but never repeat a session's additions.
            if target.get(symbol,0)>held.get(symbol,0) and (already or evidence_stale):
                target[symbol]=held.get(symbol,0)
                detail.update(action="blocked",reason="本交易日已评估新增仓位" if already else "披露证据刷新过期，暂停新增")
            pos=context["positions"].get(symbol)
            if pos and prices[symbol]/pos["average_cost"]-1<=-strategy.stop_loss:
                target[symbol]=0.
                state.setdefault("names",{}).setdefault(symbol,{})["exit"]=True
                detail.update(action="exit",reason="最新报价触及平均成本止损")
        target={s:w for s,w in target.items() if s in prices}
        changes="; ".join(f"{s}: {d['reason']}" for s,d in diagnostics.items() if d["action"] in {"add","reduce","exit"})
        orders=self._rebalance_hk(target,prices,session,turnover_band=strategy.turnover_band,force=force,
            market_id="cn",why=f"CN durable range v2 {session.date()}; {changes or 'hold/cash'}",
            allow_buys=not self._drawdown_breached("cn") and not evidence_stale and not already,
            trade_symbols={s for s,d in diagnostics.items() if d["action"] in {"add","reduce","exit"}})
        self.broker.session.merge(StrategyState(market_id="cn",strategy_id=VERSION,payload=json.dumps(state,ensure_ascii=False,allow_nan=False)))
        self.broker.session.commit()
        self._mark("cn",marker,session.date())
        self.book_status.setdefault("cn",{})["quality_diagnostics"]=diagnostics
        return orders

    def _quality_sleeve(
        self,
        ohlcv: dict[str, pd.DataFrame],
        cfg: dict[str, Any],
        defaults: HKQualityBookStrategy,
        session: pd.Timestamp,
    ) -> tuple[float, float | None]:
        lookback = _positive_int(cfg.get("lookback"), defaults.lookback)
        skip = _non_negative_int(cfg.get("skip"), defaults.skip)
        if skip >= lookback:
            skip = defaults.skip if defaults.skip < lookback else 0
        invested_on = _unit_interval(cfg.get("invested_on"), defaults.invested_on)
        if invested_on <= 0:
            invested_on = defaults.invested_on
        return quality_sleeve(
            ohlcv,
            lookback=lookback,
            skip=skip,
            invested_on=invested_on,
            risk_off_scale=_unit_interval(cfg.get("risk_off_scale"), defaults.risk_off_scale),
            target_vol=coerce_vol(cfg.get("target_vol", defaults.target_vol), defaults.target_vol),
            vol_lookback=_positive_int(cfg.get("vol_lookback"), defaults.vol_lookback),
            vol_floor=coerce_vol(cfg.get("vol_floor", defaults.vol_floor), defaults.vol_floor),
            asof=session,
            max_leverage=_leverage(cfg.get("max_leverage"), defaults.max_leverage),
            invested_strong=_unit_interval(cfg.get("invested_strong"), defaults.invested_strong),
            strong_mom=_non_negative_float(cfg.get("strong_mom"), defaults.strong_mom),
        )

    def _quality_targets(
        self,
        ohlcv: dict[str, pd.DataFrame],
        quoted: list[str],
        frac: float,
        cfg: dict[str, Any],
        defaults: HKQualityBookStrategy,
        session: pd.Timestamp,
    ) -> dict[str, float]:
        weighting = str(cfg.get("weighting", defaults.weighting) or defaults.weighting)
        if weighting.strip().lower() not in {"inv_vol", "equal", "dual_mom"}:
            weighting = defaults.weighting
        lookback = _positive_int(cfg.get("lookback"), defaults.lookback)
        skip = _non_negative_int(cfg.get("skip"), defaults.skip)
        if skip >= lookback:
            skip = defaults.skip if defaults.skip < lookback else 0
        return quality_name_targets(
            ohlcv,
            quoted,
            frac,
            session,
            vol_lookback=_positive_int(cfg.get("vol_lookback"), defaults.vol_lookback),
            vol_floor=coerce_vol(cfg.get("vol_floor", defaults.vol_floor), defaults.vol_floor),
            weighting=weighting,
            lookback=lookback,
            skip=skip,
        )

    def _rebalance_hk(
        self,
        target_weights: dict[str, float],
        prices: dict[str, float],
        session: pd.Timestamp,
        turnover_band: float = 0.02,
        force: bool = False,
        market_id: str = "hk",
        why: str | None = None,
        allow_buys: bool = True,
        trade_symbols: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        account = self.broker.get_account(market_id)
        equity = account.cash
        positions = self.broker.list_positions(market_id)
        held = {p.symbol: p.quantity for p in positions}
        for symbol, qty in held.items():
            px = prices.get(symbol)
            if px:
                equity += px * qty
        if equity <= 0:
            return []

        adapter = self.broker.adapter_for(market_id)
        sells: list[tuple[str, int]] = []
        buys: list[tuple[str, int]] = []
        missing = set(held) - set(prices)
        if missing:
            raise ValueError(f"Cannot value held positions: {sorted(missing)}")
        for symbol in sorted(set(prices) | set(held)):
            if trade_symbols is not None and symbol not in trade_symbols:
                continue
            px = prices.get(symbol)
            if px is None or px <= 0:
                continue
            target_qty = int(equity * target_weights.get(symbol, 0.0) / px)
            lot = adapter.lot_size(symbol)
            if lot > 1:
                target_qty = (target_qty // lot) * lot
            current = held.get(symbol, 0)
            diff = target_qty - current
            if diff == 0:
                continue
            if current > 0 and target_qty > 0 and abs(diff) / current <= turnover_band:
                continue
            if diff < 0:
                sells.append((symbol, min(-diff, current)))
            elif allow_buys:
                buys.append((symbol, diff))

        estimated_cash = account.cash
        for symbol, qty in sells:
            px = prices.get(symbol, 0.0)
            estimated_cash += qty * px * (1 - adapter.profile.sell_cost_ratio)
        buy_notional = sum(qty * prices[s] for s, qty in buys if s in prices)
        if buy_notional > estimated_cash * CASH_BUFFER and buy_notional > 0:
            scale = (estimated_cash * CASH_BUFFER) / buy_notional
            buys = [(s, int(qty * scale)) for s, qty in buys]
            adapter = self.broker.adapter_for(market_id)
            scaled: list[tuple[str, int]] = []
            for symbol, qty in buys:
                lot = adapter.lot_size(symbol)
                if lot > 1:
                    qty = (qty // lot) * lot
                if qty > 0:
                    scaled.append((symbol, qty))
            buys = scaled

        rationale = why or f"HK tech theme rotation rebalance {session.date()}"
        if force:
            rationale += " (manual)"
        out: list[dict[str, Any]] = []
        for symbol, qty in sells:
            if qty <= 0:
                continue
            order = self.broker.place_order(market_id, symbol, "sell", qty, rationale=rationale)
            out.append(self._record(order, rationale))
        for symbol, qty in buys:
            if qty <= 0:
                continue
            order = self.broker.place_order(market_id, symbol, "buy", qty, rationale=rationale)
            out.append(self._record(order, rationale))
        return out
