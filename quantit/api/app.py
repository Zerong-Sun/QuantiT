"""FastAPI application for the paper trading terminal."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import List, Optional

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from quantit.api.closeloop_bridge import LoopWorker, attach_closeloop_routes, make_worker
from quantit.api.frontend import mount_frontend
from quantit.api.factor_lab import factor_lab
from quantit.api.history import attach_history_routes
from quantit.api.hk_matrix import attach_hk_matrix_routes
from quantit.api.news_policy import attach_news_policy_routes
from quantit.api.fundamentals import attach_fundamentals_routes
from quantit.api.special_situations import attach_special_situations_routes
from quantit.api.runtime_status import attach_runtime_routes
from quantit.api.observatory import attach_observatory_routes
from quantit.api.trendlines import attach_trendline_routes
from quantit.api.instrument_profile import attach_instrument_profile_routes
from quantit.api.watchlist_signals import attach_watchlist_signal_routes
from quantit.news_policy.service import NewsPolicyWorker
from quantit.special_situations.service import SpecialSituationsWorker
from quantit.observatory.service import ObservatoryWorker
from quantit.api.schemas import (
    AccountOut,
    BarOut,
    InstrumentOut,
    MarketOut,
    NoteIn,
    NoteOut,
    OrderIn,
    OrderOut,
    PortfolioOut,
    PositionOut,
    QuoteOut,
    RunnerOut,
    SignalBundleOut,
    StrategyOut,
    TradeOut,
)
from quantit.markets.assets import allowed_list
from quantit.markets.display import lookup_name
from quantit.markets.registry import MarketRegistry, get_registry
from quantit.paper.books import PAPER_BOOKS, PAUSED_STRATEGIES, venue_of
from quantit.paper.broker import PaperBroker
from quantit.paper.db import create_session, session_on
from quantit.paper.notes import NoteBook
from quantit.paper.overview import build_overview
from quantit.paper.runner import PaperRunner, load_hk_theme_scores
from quantit.markets.derivatives import yahoo_atm_call
from quantit.strategy.catalog import get_strategy, list_strategies
from quantit.strategy.signals import evaluate_signals


def _bar_time(index_value, interval: str) -> str:
    ts = pd.Timestamp(index_value)
    if interval == "1d":
        return ts.strftime("%Y-%m-%d")
    return ts.isoformat()


def _name(market_id: str | None, symbol: str | None) -> str:
    if not market_id or not symbol:
        return ""
    return lookup_name(market_id, symbol)


def _order_out(order) -> OrderOut:
    return OrderOut(
        id=order.id,
        market_id=order.market_id,
        symbol=order.symbol,
        name=_name(order.market_id, order.symbol),
        side=order.side,
        quantity=order.quantity,
        status=order.status,
        fill_price=order.fill_price,
        commission=order.commission,
        reject_reason=order.reject_reason,
        rationale=order.rationale,
        created_at=order.created_at,
        fill_time=order.fill_time,
    )


def create_app(
    broker: PaperBroker | None = None,
    registry: MarketRegistry | None = None,
    notebook: NoteBook | None = None,
    runner: PaperRunner | None = None,
    closeloop_worker: LoopWorker | None = None,
) -> FastAPI:
    owned = broker is None
    registry = registry or get_registry()
    if broker is None:
        broker = PaperBroker(create_session(), registry=registry, max_quote_age_days=7)
    broker.ensure_accounts()
    notebook = notebook or NoteBook(session_on(broker.session.get_bind()), now=broker.now)
    if runner is None:
        runner = PaperRunner(broker)
        # Daily signals only change at a session close: throttle live re-evaluations
        # so free quote sources (Yahoo 429, Eastmoney IP bans) are not hammered by a
        # 60-second tick loop. QUANTIT_RUNNER_EVAL_SEC=0 re-enables per-tick eval.
        raw = os.environ.get("QUANTIT_RUNNER_EVAL_SEC", "1800")
        try:
            runner.eval_interval_sec = float(raw)
        except ValueError:
            runner.eval_interval_sec = 1800.0
        if owned:
            runner.hk_score_loader = load_hk_theme_scores
            runner.us_option_picker = yahoo_atm_call

    if closeloop_worker is None:
        closeloop_worker = make_worker() if owned else LoopWorker(force_fixture=True)
    observatory = ObservatoryWorker()
    news_policy = NewsPolicyWorker()
    try:
        special_situations = SpecialSituationsWorker()
    except Exception:
        special_situations = None

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        autostart = owned and os.environ.get("QUANTIT_RUNNER", "1") != "0"
        autostart_cl = owned and os.environ.get("QUANTIT_CLOSELOOP", "1") != "0"
        if autostart:
            runner.start_background()
        if autostart_cl:
            closeloop_worker.start_background()
        if owned and os.environ.get("QUANTIT_OBSERVATORY", "1") != "0":
            observatory.start()
        if owned and os.environ.get("QUANTIT_NEWS_POLICY", "1") != "0":
            news_policy.start()
        if owned and os.environ.get("QUANTIT_WATCHLIST", "1") != "0":
            _app.state.scanner.schedule()
        yield
        _app.state.scanner.stop.set()
        news_policy.stop()
        observatory.stop()
        runner.stop()
        closeloop_worker.stop()

    app = FastAPI(title="QuantiT Paper Terminal", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.broker = broker
    app.state.registry = registry
    app.state.notebook = notebook
    app.state.runner = runner
    app.state.closeloop_worker = closeloop_worker
    attach_closeloop_routes(app, broker, closeloop_worker)
    attach_history_routes(app)
    attach_hk_matrix_routes(app)
    attach_observatory_routes(app, observatory)
    attach_news_policy_routes(app, news_policy)
    attach_special_situations_routes(app, special_situations)
    attach_fundamentals_routes(app)
    attach_runtime_routes(app, runner)
    display = registry
    store = None
    if owned:
        from quantit.data.daily_store import DailyStore, display_registry
        store = DailyStore()
        display = display_registry(registry, store)

        @app.get("/api/v1/data/coverage")
        def coverage():
            return {"sources": store.summary()}

        @app.get("/api/v1/data/compare")
        def compare_signals(market: str, symbol: str, horizon: int = 5):
            from quantit.research.trend_screen import compare
            if market not in ("us", "hk", "cn"):
                raise HTTPException(400, "请选择美股、港股或 A 股")
            try:
                canonical = display.get(market).normalize_symbol(symbol)
                frame = store.read(market, canonical, minimum=300)
                if frame is None:
                    raise ValueError("本地库暂无足够日线，请先在工作台查看该标的")
                return compare(frame, horizon)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc

    attach_trendline_routes(app, display)
    attach_instrument_profile_routes(app, registry)
    attach_watchlist_signal_routes(app, display, store)

    def _adapter(market_id: str):
        try:
            return display.get(venue_of(market_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/v1/markets", response_model=List[MarketOut])
    def list_markets() -> List[MarketOut]:
        registered = set(registry.ids())
        out: List[MarketOut] = []
        for book in PAPER_BOOKS:
            if book.venue not in registered:
                continue
            adapter = registry.get(book.venue)
            out.append(
                MarketOut(
                    id=book.book_id,
                    name=book.label,
                    currency=adapter.profile.currency,
                    timezone=adapter.timezone,
                    session_hours=adapter.session_hours,
                    t_plus=adapter.t_plus,
                    intervals=list(adapter.supported_intervals),
                    allowed_asset_classes=allowed_list(book.venue),
                    venue=book.venue,
                    strategy_id=book.strategy_id,
                    label=book.label,
                )
            )
        return out

    @app.get("/api/v1/search", response_model=List[InstrumentOut])
    def search(market: str, q: str = "") -> List[InstrumentOut]:
        adapter = _adapter(market)
        return [InstrumentOut(**inst.__dict__) for inst in adapter.search(q)]

    @app.get("/api/v1/instrument", response_model=InstrumentOut)
    def instrument(market: str, symbol: str) -> InstrumentOut:
        adapter = _adapter(market)
        inst = adapter.instrument(symbol)
        return InstrumentOut(**inst.__dict__)

    @app.get("/api/v1/quote", response_model=QuoteOut)
    def quote(market: str, symbol: str) -> QuoteOut:
        adapter = _adapter(market)
        try:
            q = adapter.fetch_quote(symbol)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return QuoteOut(**q.__dict__)

    @app.get("/api/v1/bars", response_model=List[BarOut])
    def bars(
        market: str,
        symbol: str,
        interval: str = "1d",
        start: str = Query(default=""),
        end: str = Query(default=""),
    ) -> List[BarOut]:
        adapter = _adapter(market)
        end_ts = pd.Timestamp(end) if end else pd.Timestamp.utcnow()
        if start:
            start_ts = pd.Timestamp(start)
        elif interval == "1d":
            # Desk daily chart defaults to 2000-01-01; instruments listed later start at their first real bar.
            start_ts = pd.Timestamp("2000-01-01")
        else:
            start_ts = end_ts - pd.Timedelta(days=365)
        try:
            df = adapter.fetch_bars(symbol, interval, start_ts, end_ts)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        out: List[BarOut] = []
        for idx, row in df.iterrows():
            prices = [row["open"], row["high"], row["low"], row["close"]]
            if any(pd.isna(v) for v in prices):
                # Source returned a bar without prices; skip it rather than invent or fail the chart.
                continue
            out.append(
                BarOut(
                    time=_bar_time(idx, interval),
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=float(row["volume"]),
                )
            )
        return out

    from quantit.api.cn_quality import attach_cn_quality_routes
    attach_cn_quality_routes(app)

    @app.get("/api/v1/strategies", response_model=List[StrategyOut])
    def strategies(market: Optional[str] = None) -> List[StrategyOut]:
        return [StrategyOut(**row) for row in list_strategies(market)]

    @app.get("/api/v1/strategies/{strategy_id}", response_model=StrategyOut)
    def strategy_detail(strategy_id: str) -> StrategyOut:
        row = get_strategy(strategy_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"unknown strategy: {strategy_id}")
        return StrategyOut(**row)

    @app.get("/api/v1/signals", response_model=SignalBundleOut)
    def signals(market: str, symbol: str) -> SignalBundleOut:
        adapter = _adapter(market)
        canonical = adapter.normalize_symbol(symbol)
        end_ts = pd.Timestamp.utcnow()
        # A 252-session momentum needs more than 365 calendar days once
        # exchange holidays and skipped bars are included.
        start_ts = end_ts - pd.Timedelta(days=600)
        try:
            df = adapter.fetch_bars(canonical, "1d", start_ts, end_ts)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        scope = market if market in PAUSED_STRATEGIES else venue_of(market)
        bundle = evaluate_signals(scope, canonical, df)
        return SignalBundleOut(**bundle)

    @app.get("/api/v1/notes", response_model=List[NoteOut])
    def list_notes(market: Optional[str] = None, symbol: Optional[str] = None) -> List[NoteOut]:
        rows = notebook.list_notes(market_id=market, symbol=symbol)
        return [
            NoteOut(
                id=n.id,
                body=n.body,
                market_id=n.market_id,
                symbol=n.symbol,
                name=_name(n.market_id, n.symbol),
                created_at=n.created_at,
            )
            for n in rows
        ]

    @app.post("/api/v1/notes", response_model=NoteOut)
    def create_note(body: NoteIn) -> NoteOut:
        try:
            note = notebook.add_note(body.body, market_id=body.market_id, symbol=body.symbol)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return NoteOut(
            id=note.id,
            body=note.body,
            market_id=note.market_id,
            symbol=note.symbol,
            name=_name(note.market_id, note.symbol),
            created_at=note.created_at,
        )

    @app.delete("/api/v1/notes/{note_id}")
    def delete_note(note_id: int) -> dict:
        try:
            notebook.delete_note(note_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"ok": True}

    def _runner_out() -> RunnerOut:
        snap = runner.snapshot()
        for action in snap.get("actions") or []:
            action["name"] = _name(action.get("market_id"), action.get("symbol"))
        return RunnerOut(**snap, paused_strategies=PAUSED_STRATEGIES)

    @app.get("/api/v1/runner", response_model=RunnerOut)
    def runner_status() -> RunnerOut:
        return _runner_out()

    @app.post("/api/v1/runner/start", response_model=RunnerOut)
    def runner_start() -> RunnerOut:
        runner.start_background()
        return _runner_out()

    @app.post("/api/v1/runner/stop", response_model=RunnerOut)
    def runner_stop() -> RunnerOut:
        runner.stop()
        return _runner_out()

    @app.post("/api/v1/runner/tick", response_model=RunnerOut)
    def runner_tick(
        market: Optional[str] = None,
        force: bool = False,
    ) -> RunnerOut:
        if market in PAUSED_STRATEGIES:
            raise HTTPException(409, PAUSED_STRATEGIES[market])
        markets = (market,) if market else None
        try:
            runner.tick(markets=markets, force=force)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _runner_out()

    @app.get("/api/v1/accounts", response_model=List[AccountOut])
    def accounts() -> List[AccountOut]:
        return [
            AccountOut(
                market_id=a.market_id,
                currency=a.currency,
                cash=a.cash,
                initial_cash=a.initial_cash,
            )
            for a in broker.list_accounts()
        ]

    @app.get("/api/v1/orders", response_model=List[OrderOut])
    def orders(market: Optional[str] = None) -> List[OrderOut]:
        return [_order_out(o) for o in broker.list_orders(market)]

    @app.get("/api/v1/trades", response_model=List[TradeOut])
    def trades(market: Optional[str] = None) -> List[TradeOut]:
        return [
            TradeOut(
                id=t.id,
                order_id=t.order_id,
                market_id=t.market_id,
                symbol=t.symbol,
                name=_name(t.market_id, t.symbol),
                side=t.side,
                quantity=t.quantity,
                price=t.price,
                commission=t.commission,
                timestamp=t.timestamp,
            )
            for t in broker.list_trades(market)
        ]

    @app.get("/api/v1/positions", response_model=List[PositionOut])
    def positions(market: Optional[str] = None) -> List[PositionOut]:
        return [
            PositionOut(
                market_id=p.market_id,
                symbol=p.symbol,
                name=_name(p.market_id, p.symbol),
                quantity=p.quantity,
                avg_cost=p.avg_cost,
            )
            for p in broker.list_positions(market)
        ]

    @app.get("/api/v1/portfolio", response_model=PortfolioOut)
    def portfolio() -> PortfolioOut:
        return PortfolioOut(**build_overview(broker, daily_store=store))

    @app.post("/api/v1/orders", response_model=OrderOut)
    def place_order(body: OrderIn) -> OrderOut:
        _adapter(body.market)
        try:
            order = broker.place_order(
                body.market,
                body.symbol,
                body.side,
                body.quantity,
                rationale=body.rationale,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return _order_out(order)

    @app.get("/api/health")
    async def health() -> dict:
        return {"status": "ok"}

    app.get("/api/v1/factor-lab")(factor_lab)
    mount_frontend(app)
    return app


app = None


def get_app() -> FastAPI:
    global app
    if app is None:
        app = create_app()
    return app
