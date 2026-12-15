"""Reproduce MASTER's original HK seed and measure initialization sensitivity."""

from scripts.run_master_lab import ROOT, predict
from quantit.research.factor_lab import local_panel


def main():
    r, extra, mask, y, _, _ = local_panel(ROOT, "hk")
    # Missing outcomes are never used for optimization or to decide inference coverage.
    for seed in (42, 7, 101):
        score = predict(r, extra, mask, y.reindex(r.index), seed)
        path = ROOT / "validation" / f"hk_master_{seed}.parquet"
        path.parent.mkdir(exist_ok=True)
        score.loc["2024":].to_parquet(path)
        print(seed, score.count(axis=1).tail(), flush=True)


if __name__ == "__main__":
    main()
