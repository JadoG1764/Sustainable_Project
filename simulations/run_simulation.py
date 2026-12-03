"""Monte Carlo weight simulation: how robust is each county's rank to the weights?

Steps 2-3 of the weight simulation. Reads county_scores.json (from build_scores.py),
draws random weight sets from a Dirichlet distribution over the four metrics,
ranks every complete county under each set, and summarizes each county's rank
distribution. alpha=1 samples every way of splitting the weights equally often;
larger alpha concentrates draws near equal weights, smaller alpha near one metric.

Usage: python simulations/run_simulation.py [--samples N] [--seed S] [--alpha A] [--top-k K ...]
                                            [--name LABEL] [--scores PATH] [--output-dir PATH]
Output: one JSON file per run in <output-dir> (default simulations/results/sim_runs/),
named <UTC time>_n<samples>_a<alpha>_s<seed>[_<label>].json. Earlier runs are never
overwritten; the seed, sample count, alpha and numpy version reproduce the weights.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sys

import numpy as np

RESULTS = Path(__file__).resolve().parent / "results"
SIM_RUNS = RESULTS / "sim_runs"
CHUNK = 1000  # draws per batch, bounding memory for large county counts


def load_scores(path):
    """Return metric names, complete county FIPS, their score matrix, and the source table."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    metrics = data["metadata"]["metrics"]
    fips = [f for f, entry in data["counties"].items() if entry["complete"]]
    if not fips:
        raise ValueError("No counties have all four metric scores")
    scores = np.array([[data["counties"][f]["scores"][m] for m in metrics] for f in fips], dtype=float)
    if not np.isfinite(scores).all() or (scores < 0).any() or (scores > 1).any():
        raise ValueError("County scores must be finite values in [0, 1]")
    return metrics, fips, scores, data


def competition_ranks(totals):
    """Rank each column descending; tied totals share the best rank (1, 2, 2, 4)."""
    ordered = np.sort(-totals, axis=0)
    ranks = np.empty(totals.shape, dtype=np.int64)
    for j in range(totals.shape[1]):
        ranks[:, j] = np.searchsorted(ordered[:, j], -totals[:, j], side="left") + 1
    return ranks


def sample_weights(samples, alpha, n_metrics, seed):
    """Draw weight sets that are nonnegative and sum to 1."""
    if samples < 1:
        raise ValueError("--samples must be at least 1")
    if not math.isfinite(alpha) or alpha <= 0:
        raise ValueError("--alpha must be finite and positive")
    return np.random.default_rng(seed).dirichlet([alpha] * n_metrics, size=samples)


def percentile_from_histogram(cumulative, total, q):
    """Smallest rank whose cumulative share reaches q, per county."""
    return np.argmax(cumulative >= q * total, axis=1) + 1


def simulate(scores, weights, top_k):
    """Accumulate rank histograms and score moments over all weight draws."""
    n_counties, n_draws = scores.shape[0], weights.shape[0]
    histogram = np.zeros((n_counties, n_counties), dtype=np.int64)
    total_sum = np.zeros(n_counties)
    total_sq = np.zeros(n_counties)
    rows = np.arange(n_counties)[:, None]
    for start in range(0, n_draws, CHUNK):
        totals = scores @ weights[start:start + CHUNK].T          # counties x draws
        ranks = competition_ranks(totals)
        flat = (rows * n_counties + (ranks - 1)).ravel()
        histogram += np.bincount(flat, minlength=n_counties ** 2).reshape(n_counties, n_counties)
        total_sum += totals.sum(axis=1)
        total_sq += (totals ** 2).sum(axis=1)
    cumulative = histogram.cumsum(axis=1)
    mean_total = total_sum / n_draws
    stats = {
        "mean_total": mean_total,
        "std_total": np.sqrt(np.maximum(total_sq / n_draws - mean_total ** 2, 0)),
        "mean_rank": (histogram * np.arange(1, n_counties + 1)).sum(axis=1) / n_draws,
        "median_rank": percentile_from_histogram(cumulative, n_draws, 0.5),
        "rank_p5": percentile_from_histogram(cumulative, n_draws, 0.05),
        "rank_p95": percentile_from_histogram(cumulative, n_draws, 0.95),
        "best_rank": np.argmax(histogram > 0, axis=1) + 1,
        "worst_rank": n_counties - np.argmax(histogram[:, ::-1] > 0, axis=1),
    }
    for k in top_k:
        stats[f"top{k}_share"] = cumulative[:, min(k, n_counties) - 1] / n_draws
    return stats


def run_id(timestamp, args):
    """File-name-safe run identifier from the UTC time and the run settings."""
    label = re.sub(r"[^A-Za-z0-9-]+", "-", args.name or "").strip("-")
    return f"{timestamp:%Y%m%dT%H%M%SZ}_n{args.samples}_a{args.alpha:g}_s{args.seed}" + (f"_{label}" if label else "")


def summarize(metrics, fips, scores, data, stats, args, scores_path, timestamp):
    """Build the per-county summary, ordered by mean rank (most robust first)."""
    baseline = data["metadata"]["baseline_weights"]
    base_vector = np.array([baseline[m] for m in metrics], dtype=float)
    base_totals = scores @ (base_vector / base_vector.sum())
    base_ranks = competition_ranks(base_totals[:, None])[:, 0]
    counties = {}
    for i in np.argsort(stats["mean_rank"], kind="stable"):
        entry = data["counties"][fips[i]]
        record = {"name": entry["name"], "state": entry["state"],
                  "scores": {m: round(entry["scores"][m], 6) for m in metrics},
                  "baseline_total": round(float(base_totals[i]), 6),
                  "baseline_rank": int(base_ranks[i])}
        for key, values in stats.items():
            value = values[i]
            record[key] = int(value) if np.issubdtype(type(value), np.integer) else round(float(value), 6)
        counties[fips[i]] = record
    excluded = len(data["counties"]) - len(fips)
    metadata = {
        "run_id": run_id(timestamp, args), "name": args.name,
        "generated_utc": timestamp.isoformat(timespec="seconds"),
        "samples": args.samples, "seed": args.seed, "alpha": args.alpha,
        "weight_distribution": f"Dirichlet({args.alpha:g}) over {len(metrics)} metrics",
        "numpy_version": np.__version__,
        "reproduce": "numpy.random.default_rng(seed).dirichlet([alpha] * len(metrics), size=samples)",
        "top_k": args.top_k, "metrics": metrics, "baseline_weights": baseline,
        "counties_ranked": len(fips), "counties_excluded_incomplete": excluded,
        "rank_method": "1 + number of counties with a strictly higher total (ties share the best rank)",
        "percentiles": "rank_p5/median_rank/rank_p95 are the 5th/50th/95th percentile ranks over all draws",
        "order": "counties sorted by mean_rank (best first)",
        "scores_file": str(Path(scores_path).name),
        "scores_sha256": hashlib.sha256(Path(scores_path).read_bytes()).hexdigest(),
        "scores_generated_utc": data["metadata"]["generated_utc"],
        "water_allow_unresolved": data["metadata"]["water_allow_unresolved"],
    }
    return {"metadata": metadata, "counties": counties}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scores", type=Path, default=RESULTS / "county_scores.json")
    parser.add_argument("--output-dir", type=Path, default=SIM_RUNS)
    parser.add_argument("--samples", type=int, default=10_000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--alpha", type=float, default=1.0,
                        help="Dirichlet concentration (default 1: uniform over all weightings)")
    parser.add_argument("--top-k", type=int, nargs="+", default=[10, 50],
                        help="Report the share of draws placing each county in the top K (default: 10 50)")
    parser.add_argument("--name", help="Optional label appended to the run file name, e.g. baseline")
    args = parser.parse_args(argv)
    timestamp = datetime.now(timezone.utc)
    path = None
    try:
        if any(k < 1 for k in args.top_k):
            raise ValueError("--top-k values must be at least 1")
        metrics, fips, scores, data = load_scores(args.scores)
        weights = sample_weights(args.samples, args.alpha, len(metrics), args.seed)
        stats = simulate(scores, weights, args.top_k)
        summary = summarize(metrics, fips, scores, data, stats, args, args.scores, timestamp)
        args.output_dir.mkdir(parents=True, exist_ok=True)
        path = args.output_dir / f"{summary['metadata']['run_id']}.json"
        with path.open("x", encoding="utf-8") as handle:  # "x": never overwrite an earlier run
            handle.write(json.dumps(summary, indent=2, allow_nan=False) + "\n")
    except FileExistsError:
        parser.exit(2, f"error: run file already exists: {path}\n")
    except (OSError, ValueError, KeyError) as error:
        parser.exit(2, f"error: {error}\n")
    print(f"Ranked {len(fips)} counties over {args.samples} weight draws; wrote {path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
