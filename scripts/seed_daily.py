"""Seed the display database from a verified raw feed, without touching the ledgers."""
from pathlib import Path
import argparse

from quantit.data.daily_store import DailyStore, ZONES
from quantit.paper.history_data import load_bundle, adjusted


def seed(root, store):
    manifest, frames = load_bundle(root)
    for symbol, frame in frames.items():
        venue = manifest["symbols"][symbol]["venue"]
        if venue not in ZONES or "adj_close" not in frame:
            continue
        store.save(venue, symbol, "Yahoo 历史快照", "收盘复权", adjusted(frame))
    return store.summary()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("feed", type=Path)
    print(seed(parser.parse_args().feed, DailyStore()))
