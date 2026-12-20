"""Refresh local chart data for the observation universe and current paper baskets."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import time

from quantit.data.daily_store import DailyStore, clean, cutoff, sources
from quantit.markets.assets import asset_class
from quantit.paper.books import venue_of
from quantit.paper.recovery import BOOK_SYMBOLS


def instruments():
    path = Path(__file__).resolve().parents[1]/"quantit/api/watch_universe.json"
    pool = {tuple(pair) for pair in json.loads(path.read_text())}
    for book, symbols in BOOK_SYMBOLS.items():
        venue = venue_of(book)
        for symbol in symbols:
            if asset_class(venue, symbol) in {"equity", "etf"}:
                pool.add((venue,symbol))
    return sorted(pool, key=lambda pair: (pair[0] == "cn", pair))


def sync(store, pair):
    venue, symbol = pair
    target = cutoff(venue)
    local = store.read(venue, symbol)
    if local is not None and local.index[-1] >= target:
        return "cached"
    reasons = []
    for name, basis, load in sources(venue, symbol):
        try:
            frame = clean(load(), venue)
            store.save(venue,symbol,name,basis,frame)
            if frame.index[-1] >= target:
                return name
            reasons.append(f"{name} {frame.index[-1].date()}")
        except Exception as exc:
            reasons.append(f"{name} {type(exc).__name__}")
        finally:
            time.sleep(.4)
    return "pending " + ", ".join(reasons)


if __name__ == "__main__":
    store = DailyStore()
    pairs = instruments()
    with ThreadPoolExecutor(max_workers=3) as pool:
        for pair, result in zip(pairs, pool.map(lambda pair: sync(store, pair), pairs)):
            print(*pair, result, flush=True)
