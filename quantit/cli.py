"""Command-line interface for QuantiT."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

DEFAULT_LOG_MAX_BYTES = 5 * 1024 * 1024
DEFAULT_LOG_BACKUPS = 5


def maybe_serve_log_config() -> dict | None:
    """Rotating file + console logging when ``QUANTIT_LOG_FILE`` is set.

    Unset (local ``quantit serve``) keeps uvicorn's default console config.
    """
    raw = os.environ.get("QUANTIT_LOG_FILE", "").strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        max_bytes = int(os.environ.get("QUANTIT_LOG_MAX_BYTES", str(DEFAULT_LOG_MAX_BYTES)))
    except ValueError:
        max_bytes = DEFAULT_LOG_MAX_BYTES
    try:
        backup_count = int(os.environ.get("QUANTIT_LOG_BACKUPS", str(DEFAULT_LOG_BACKUPS)))
    except ValueError:
        backup_count = DEFAULT_LOG_BACKUPS
    max_bytes = max(1024, max_bytes)
    backup_count = max(1, backup_count)
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "default": {
                "format": "%(asctime)s %(levelname)s %(name)s %(message)s",
            },
        },
        "handlers": {
            "console": {
                "class": "logging.StreamHandler",
                "formatter": "default",
                "stream": "ext://sys.stderr",
            },
            "file": {
                "class": "logging.handlers.RotatingFileHandler",
                "formatter": "default",
                "filename": str(path),
                "maxBytes": max_bytes,
                "backupCount": backup_count,
                "encoding": "utf-8",
            },
        },
        "root": {
            "level": "INFO",
            "handlers": ["console", "file"],
        },
        "loggers": {
            "uvicorn": {"handlers": ["console", "file"], "level": "INFO", "propagate": False},
            "uvicorn.error": {"handlers": ["console", "file"], "level": "INFO", "propagate": False},
            "uvicorn.access": {"handlers": ["console", "file"], "level": "INFO", "propagate": False},
        },
    }


def _cmd_backtest(args: argparse.Namespace) -> None:
    from quantit.analysis.metrics import compute_metrics, format_metrics
    from quantit.data.loader import DataLoader
    from quantit.engine.backtester import Backtester
    from quantit.strategy.technical import MACrossoverStrategy

    loader = DataLoader()
    data = loader.load(args.symbol, args.start, args.end)
    strategy = MACrossoverStrategy(fast_period=args.fast, slow_period=args.slow)
    result = Backtester().run(strategy, data, symbol=args.symbol)
    metrics = compute_metrics(result)
    print(format_metrics(metrics))


def _cmd_research(args: argparse.Namespace) -> None:
    from quantit.research.run import run_research
    from quantit.research.universes import CN_QUALITY, HK_QUALITY, default_research_symbols

    raw = (args.symbols or "").strip()
    if raw:
        symbols = [s.strip() for s in raw.split(",") if s.strip()]
    elif args.strategy == "hk_quality_book":
        symbols = list(HK_QUALITY)
    elif args.strategy == "cn_quality_book":
        symbols = list(CN_QUALITY)
    else:
        symbols = default_research_symbols()
    run_research(
        args.strategy,
        symbols=symbols,
        start=args.start,
        end=args.end,
        train=args.train,
        test=args.test,
        step=args.step,
        promote=args.promote,
        report_path=args.report or None,
    )


def _cmd_brief(args: argparse.Namespace) -> None:
    from quantit.research.brief import (
        BriefError,
        build_brief_markdown,
        call_llm,
        parse_llm_proposal,
        write_brief,
        write_proposal,
    )

    markdown, _articles = build_brief_markdown(lookback_days=args.lookback)
    path = write_brief(markdown)
    print(f"Brief written to {path}")
    print("Open it in Cursor and ask for a policy-calendar patch. Not a trade signal.")
    if not args.llm:
        return
    try:
        raw = call_llm(markdown)
        payload = parse_llm_proposal(raw)
    except BriefError as exc:
        raise SystemExit(str(exc)) from exc
    dest = write_proposal(payload)
    print(f"LLM proposal written to {dest} (not merged, runner does not read this file).")


def _format_article(article) -> str:
    ts = article.datetime.strftime("%Y-%m-%d %H:%M")
    headline = article.headline or "(no headline)"
    source = article.source or "unknown"
    url = f"\n    {article.url}" if article.url else ""
    return f"[{ts}] {article.symbol} | {source}\n    {headline}{url}"


def _cmd_news(args: argparse.Namespace) -> None:
    from quantit.data.news import NewsAPIError, NewsClient

    try:
        client = NewsClient()
    except NewsAPIError as exc:
        raise SystemExit(str(exc)) from exc

    symbol = None if args.general else args.symbol

    if args.watch:
        print(f"Watching news every {args.interval}s (Ctrl+C to stop)...")

        def _print(article) -> None:
            print(_format_article(article), flush=True)

        try:
            client.watch(
                symbol=symbol,
                interval_sec=args.interval,
                lookback_days=args.lookback,
                callback=_print,
            )
        except NewsAPIError as exc:
            raise SystemExit(str(exc)) from exc
        except KeyboardInterrupt:
            print("\nStopped.")
        return

    try:
        articles = client.poll(symbol, lookback_days=args.lookback)
    except NewsAPIError as exc:
        raise SystemExit(str(exc)) from exc

    if not articles:
        print("No headlines returned.")
        return
    for article in articles[: args.limit]:
        print(_format_article(article))
        print()


def _cmd_news_policy(args: argparse.Namespace) -> None:
    from quantit.news_policy.service import refresh_news_policy
    from quantit.news_policy.store import NewsPolicyStore

    store = NewsPolicyStore()
    if args.news_policy_command == "refresh":
        result = refresh_news_policy(store)
        print(
            f"inserted={result['inserted']} updated={result['updated']} "
            f"total={result['total']} at {result['updated_at']}"
        )
        for source in result["sources"]:
            state = source["error"] or f"{source['item_count']} items"
            print(f"  {source['id']}: {state}")
        return
    rows = store.query(
        market=args.market,
        category=args.category,
        days=args.days or None,
        symbol=args.symbol or None,
        q=args.q or None,
        limit=args.limit,
    )
    if not rows:
        print("No news or policy items in the local archive.")
        return
    for row in rows:
        stamp = (row.get("published_at") or row.get("fetched_at") or "")[:19]
        print(f"[{stamp}] {row['market']} {row['category']} | {row['source']}")
        print(f"    {row['title']}")
        if row.get("url"):
            print(f"    {row['url']}")
        print()


def _cmd_serve(args: argparse.Namespace) -> None:
    try:
        import uvicorn
    except ImportError as exc:
        raise SystemExit("Install the paper extra: pip install -e '.[paper]'") from exc

    import threading
    import time
    import webbrowser

    from quantit.api.app import create_app

    url = f"http://{args.host}:{args.port}/"
    print(f"Paper terminal UI: {url}", flush=True)
    print("Do not open web/index.html as a file.", flush=True)

    if args.open_browser:
        def _open() -> None:
            time.sleep(1.0)
            webbrowser.open(url)

        threading.Thread(target=_open, daemon=True).start()

    log_config = maybe_serve_log_config()
    run_kw: dict = {
        "factory": True,
        "host": args.host,
        "port": args.port,
        "reload": args.reload,
    }
    if log_config is not None:
        run_kw["log_config"] = log_config
    uvicorn.run(create_app, **run_kw)


def main() -> None:
    parser = argparse.ArgumentParser(description="QuantiT quantitative trading platform")
    parser.add_argument("--version", action="version", version="QuantiT 0.1.0")
    sub = parser.add_subparsers(dest="command")

    backtest = sub.add_parser("backtest", help="Run a backtest")
    backtest.add_argument("--symbol", default="AAPL")
    backtest.add_argument("--start", default="2020-01-01")
    backtest.add_argument("--end", default="2024-12-31")
    backtest.add_argument("--fast", type=int, default=10)
    backtest.add_argument("--slow", type=int, default=30)

    news = sub.add_parser("news", help="Fetch US equity news via Finnhub (testing, no trading)")
    news.add_argument("--symbol", default="AAPL")
    news.add_argument("--general", action="store_true", help="General market news instead of one symbol")
    news.add_argument("--lookback", type=int, default=1, help="Lookback days for company news")
    news.add_argument("--limit", type=int, default=20, help="Max headlines to print")
    news.add_argument("--watch", action="store_true", help="Poll repeatedly")
    news.add_argument("--interval", type=int, default=30, help="Watch interval in seconds")

    serve = sub.add_parser("serve", help="Run the paper trading API server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true")
    serve.add_argument(
        "--open",
        dest="open_browser",
        action="store_true",
        default=True,
        help="Open the UI in a browser (default)",
    )
    serve.add_argument(
        "--no-open",
        dest="open_browser",
        action="store_false",
        help="Do not open a browser",
    )

    research = sub.add_parser("research", help="Walk-forward parameter study (OOS vs buy-and-hold)")
    research.add_argument("--strategy", default="tsmom", choices=("tsmom", "us_book", "ma_crossover",
                          "rsi_mean_reversion", "theme_rotation", "hk_quality_book", "cn_quality_book"))
    research.add_argument("--symbols", default="", help="Comma-separated symbols (default: US quality book, not Nasdaq)")
    research.add_argument("--start", default="2012-01-01")
    research.add_argument("--end", default="2024-12-31")
    research.add_argument("--train", type=int, default=504)
    research.add_argument("--test", type=int, default=126)
    research.add_argument("--step", type=int, default=126)
    research.add_argument("--promote", action="store_true", help="Write active_params.yaml only if the promote gate passes on the paper quality universe (not Nasdaq)")
    research.add_argument("--report", default="", help="HTML report path")

    brief = sub.add_parser("brief", help="Policy/international brief from Finnhub (no sentiment trading)")
    brief.add_argument("--lookback", type=int, default=7)
    brief.add_argument("--llm", action="store_true", help="Optional LLM JSON proposal (not auto-merged)")

    news_policy = sub.add_parser("news-policy", help="Refresh or list the local news and policy archive")
    news_policy_sub = news_policy.add_subparsers(dest="news_policy_command")
    news_policy_sub.add_parser("refresh", help="Fetch public feeds into the local SQLite archive")
    news_policy_list = news_policy_sub.add_parser("list", help="List archived news and policy items")
    news_policy_list.add_argument("--market", choices=("US", "HK", "CN", "GLOBAL"))
    news_policy_list.add_argument("--category", choices=("policy", "macro", "market", "sector", "company"))
    news_policy_list.add_argument("--days", type=int, default=7)
    news_policy_list.add_argument("--symbol", default="")
    news_policy_list.add_argument("--q", default="")
    news_policy_list.add_argument("--limit", type=int, default=20)

    args = parser.parse_args()

    if args.command == "backtest":
        _cmd_backtest(args)
    elif args.command == "news":
        _cmd_news(args)
    elif args.command == "serve":
        _cmd_serve(args)
    elif args.command == "research":
        _cmd_research(args)
    elif args.command == "brief":
        _cmd_brief(args)
    elif args.command == "news-policy":
        if args.news_policy_command not in {"refresh", "list"}:
            news_policy.print_help()
            raise SystemExit(2)
        _cmd_news_policy(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
