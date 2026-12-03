"""Robustness analyses: which counties are best regardless of how the scores are combined?

Reads county_scores.json (from build_scores.py) and runs six analyses on the counties
with all four scores:

1. Pareto layers: counties no other county matches or beats on every metric (layer 1),
   then the front of the remainder (layer 2), and so on. Uses no weights at all.
2. SMAA acceptability and central weights: over Dirichlet weight draws, the share of
   draws placing each county first (or in the top K), and the average weights of those
   draws, i.e. the typical weighting under which the county wins.
3. Stability intervals: for each metric, how far its baseline weight can move (the other
   weights rescaled to keep their ratios) before the top-1 or top-K set changes. Exact,
   because combined scores are linear in each weight.
4. Data-derived weights: entropy weights (more weight to metrics that vary more) and
   CRITIC weights (more weight to metrics that vary more and agree less with the others).
5. Normalization sensitivity: min-max as delivered, min-max rescaled to the complete
   counties, percentile rank, and z-score. Rank and z-score results equal those computed
   from raw values, since each delivered score is a decreasing affine function of its raw
   value (infrastructure: of its distance-based suitability).
6. Aggregation sensitivity: weighted arithmetic mean (baseline), weighted geometric mean
   (a zero on any weighted metric gives zero: no compensation), TOPSIS, and the worst
   single metric (unweighted).

Analyses 4-6 vary one factor at a time from the baseline (min-max scores, baseline
weights, arithmetic mean). Each county records its rank in every scenario and how many
scenarios place it in the first top-K; counties in that top K in at least half the
scenarios form the shortlist.

Usage: python simulations/analyze.py [--samples N] [--seed S] [--alpha A] [--top-k K ...]
                                     [--name LABEL] [--scores PATH] [--output-dir PATH]
Output: one JSON file per run in <output-dir> (default simulations/results/analyses/),
named like the simulation runs; a summary is printed to stdout.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_simulation import RESULTS, competition_ranks, load_scores, run_id, sample_weights  # noqa: E402

ANALYSES = RESULTS / "analyses"
CHUNK = 1000   # weight draws per batch
ROW_CHUNK = 500  # county rows per batch in pairwise computations


# ---------------------------------------------------------------- shared helpers

def average_ranks(values):
    """Ascending ranks 1..n; ties share the average of their positions."""
    _, inverse, counts = np.unique(values, return_inverse=True, return_counts=True)
    ends = np.cumsum(counts)
    return (ends - (counts - 1) / 2)[inverse]


def kendall_tau_b(x, y):
    """Kendall's tau-b between two score vectors, accounting for ties."""
    concordance = ties_x = ties_y = 0.0
    for start in range(0, len(x), ROW_CHUNK):
        sx = np.sign(x[start:start + ROW_CHUNK, None] - x[None, :])
        sy = np.sign(y[start:start + ROW_CHUNK, None] - y[None, :])
        concordance += (sx * sy).sum()
        ties_x += np.abs(sx).sum()
        ties_y += np.abs(sy).sum()
    return float(concordance / np.sqrt(ties_x * ties_y)) if ties_x and ties_y else float("nan")


def spearman(x, y):
    """Spearman correlation: Pearson correlation of average ranks."""
    rx, ry = average_ranks(x), average_ranks(y)
    if rx.std() == 0 or ry.std() == 0:
        return float("nan")
    return float(np.corrcoef(rx, ry)[0, 1])


def jaccard(a, b):
    """Overlap of two boolean membership vectors."""
    union = (a | b).sum()
    return float((a & b).sum() / union) if union else 1.0


def ranks_of(totals):
    """Competition ranks of one vector of totals (1 = best, ties share the best rank)."""
    return competition_ranks(np.asarray(totals, dtype=float)[:, None])[:, 0]


def finite_or_none(value):
    return None if value is None or not np.isfinite(value) else round(float(value), 6)


# ---------------------------------------------------------------- 1. Pareto layers

def pareto_layers(scores):
    """Layer of every county: 1 = not dominated, 2 = not dominated once layer 1 is removed, ..."""
    n = len(scores)
    dominated_by = np.zeros((n, n), dtype=bool)   # [i, j]: county j dominates county i
    for start in range(0, n, ROW_CHUNK):
        block = scores[start:start + ROW_CHUNK, None, :]
        dominated_by[start:start + ROW_CHUNK] = ((scores[None] >= block).all(2)
                                                 & (scores[None] > block).any(2))
    remaining = dominated_by.sum(1)
    layers = np.zeros(n, dtype=np.int64)
    layer = 0
    while (layers == 0).any():
        layer += 1
        front = (layers == 0) & (remaining == 0)
        layers[front] = layer
        remaining -= dominated_by[:, front].sum(1)
    return layers


# ---------------------------------------------------------------- 2. SMAA

def monte_carlo(scores, weights, ks):
    """Top-K counts, summed weights of those draws, and mean rank for every county."""
    n, m = scores.shape
    counts = {k: np.zeros(n) for k in ks}
    weight_sums = {k: np.zeros((n, m)) for k in ks}
    rank_sum = np.zeros(n)
    for start in range(0, len(weights), CHUNK):
        chunk = weights[start:start + CHUNK]
        ranks = competition_ranks(scores @ chunk.T)
        rank_sum += ranks.sum(1)
        for k in ks:
            mask = ranks <= k
            counts[k] += mask.sum(1)
            weight_sums[k] += mask.astype(float) @ chunk
    return counts, weight_sums, rank_sum / len(weights)


def smaa(scores, weights, ks):
    """Acceptability (share of draws in the top K) and central weights per county."""
    counts, weight_sums, mean_rank = monte_carlo(scores, weights, ks)
    result = {"mean_rank": mean_rank, "share": {}, "central": {}, "rank_at_central": {}}
    for k in ks:
        share = counts[k] / len(weights)
        central = np.full(weight_sums[k].shape, np.nan)
        hit = counts[k] > 0
        central[hit] = weight_sums[k][hit] / counts[k][hit, None]
        rank_at = np.zeros(len(scores), dtype=np.int64)
        for i in np.flatnonzero(hit):
            rank_at[i] = ranks_of(scores @ central[i])[i]
        result["share"][k], result["central"][k], result["rank_at_central"][k] = share, central, rank_at
    return result


# ---------------------------------------------------------------- 3. stability intervals

def stability_intervals(scores, base, k):
    """Per metric, the weight range around the baseline over which the top-k set is unchanged.

    Moving metric j's weight to w and rescaling the others to keep their ratios gives
    total_i(w) = b_i + w * (x_ij - b_i), linear in w. The set changes where a member's
    total crosses a non-member's. Endpoints are ties. Returns per metric: baseline weight,
    lower, upper, and the indices of the (member, outsider) pair crossing at each end.
    """
    base = np.asarray(base, dtype=float) / np.sum(base)
    totals = scores @ base
    inside = ranks_of(totals) <= k
    out = []
    for j in range(scores.shape[1]):
        w0 = base[j]
        entry = {"baseline": w0, "lower": 0.0, "upper": 1.0, "lower_pair": None, "upper_pair": None}
        if inside.all():
            out.append(entry)
            continue
        others = base.copy()
        others[j] = 0
        mix = others / others.sum() if others.sum() > 0 else others
        slope = scores[:, j] - scores @ mix
        members, outsiders = np.flatnonzero(inside), np.flatnonzero(~inside)
        gap = totals[members, None] - totals[None, outsiders]          # >= 0 at w0
        rate = slope[members, None] - slope[None, outsiders]
        with np.errstate(divide="ignore", invalid="ignore"):
            cross = w0 - gap / rate
        below = np.where(rate > 0, cross, -np.inf)
        above = np.where(rate < 0, cross, np.inf)
        if np.isfinite(below).any():
            i, o = np.unravel_index(np.argmax(below), below.shape)
            if below[i, o] > 0:
                entry["lower"], entry["lower_pair"] = float(below[i, o]), (members[i], outsiders[o])
        if np.isfinite(above).any():
            i, o = np.unravel_index(np.argmin(above), above.shape)
            if above[i, o] < 1:
                entry["upper"], entry["upper_pair"] = float(above[i, o]), (members[i], outsiders[o])
        out.append(entry)
    return out


# ---------------------------------------------------------------- 4. data-derived weights

def entropy_weights(scores):
    """Shannon-entropy weights: 1 - normalized entropy of each metric's share distribution."""
    n, m = scores.shape
    divergence = np.zeros(m)
    if n > 1:
        for j in range(m):
            column = scores[:, j]
            if column.sum() <= 0 or np.ptp(column) == 0:
                continue
            p = column / column.sum()
            nonzero = p[p > 0]
            divergence[j] = 1 + (nonzero * np.log(nonzero)).sum() / np.log(n)
    return divergence / divergence.sum() if divergence.sum() > 0 else np.full(m, 1 / m)


def critic_weights(scores):
    """CRITIC weights: standard deviation times total disagreement (1 - Pearson r) with the others."""
    m = scores.shape[1]
    std = scores.std(axis=0)
    with np.errstate(divide="ignore", invalid="ignore"):
        corr = np.nan_to_num(np.corrcoef(scores, rowvar=False), nan=0.0) if len(scores) > 1 else np.eye(m)
    np.fill_diagonal(corr, 1.0)
    information = std * (1 - corr).sum(axis=1)
    return information / information.sum() if information.sum() > 0 else np.full(m, 1 / m)


# ---------------------------------------------------------------- 5. normalizations

def normalize(scores, method):
    """Re-express delivered (higher-is-better) scores under another normalization."""
    if method == "minmax":
        return scores
    if method == "minmax_complete":
        low, span = scores.min(0), np.ptp(scores, axis=0)
        return np.where(span > 0, (scores - low) / np.where(span > 0, span, 1), 1.0)
    if method == "rank":
        n = len(scores)
        if n == 1:
            return np.ones_like(scores)
        return np.column_stack([(average_ranks(c) - 1) / (n - 1) for c in scores.T])
    if method == "zscore":
        std = scores.std(0)
        return np.where(std > 0, (scores - scores.mean(0)) / np.where(std > 0, std, 1), 0.0)
    raise ValueError(f"unknown normalization: {method}")


NORMALIZATIONS = ["minmax", "minmax_complete", "rank", "zscore"]


# ---------------------------------------------------------------- 6. aggregations

def aggregate(scores, weights, method):
    """Combined score per county under an aggregation rule (higher is better)."""
    w = np.asarray(weights, dtype=float) / np.sum(weights)
    if method == "arithmetic":
        return scores @ w
    if method == "geometric":
        if (scores < 0).any():
            raise ValueError("geometric mean needs nonnegative scores")
        totals = np.exp(np.log(np.where(scores > 0, scores, 1.0)) @ w)
        totals[((scores == 0) & (w > 0)).any(1)] = 0.0
        return totals
    if method == "topsis":
        norms = np.linalg.norm(scores, axis=0)
        v = np.where(norms > 0, scores / np.where(norms > 0, norms, 1), 0.0) * w
        to_ideal = np.linalg.norm(v - v.max(0), axis=1)
        to_anti = np.linalg.norm(v - v.min(0), axis=1)
        denom = to_ideal + to_anti
        return np.where(denom > 0, to_anti / np.where(denom > 0, denom, 1), 0.5)
    if method == "worst_metric":
        return scores.min(1)
    raise ValueError(f"unknown aggregation: {method}")


# ---------------------------------------------------------------- scenarios and report

def scenario_totals(scores, base):
    """One-at-a-time variations from the baseline: name -> (description, totals, weights used)."""
    ent, crit = entropy_weights(scores), critic_weights(scores)
    s = {"baseline": ("min-max scores, baseline weights, arithmetic mean", scores @ base, base)}
    s["weights_entropy"] = ("entropy weights", scores @ ent, ent)
    s["weights_critic"] = ("CRITIC weights", scores @ crit, crit)
    for method in NORMALIZATIONS[1:]:
        s[f"norm_{method}"] = (f"{method} normalization", normalize(scores, method) @ base, base)
    for method in ["geometric", "topsis", "worst_metric"]:
        s[f"agg_{method}"] = (f"{method} aggregation", aggregate(scores, base, method), base)
    return s


def county_ref(data, fips, i, extra=None):
    entry = data["counties"][fips[i]]
    return {"fips": fips[i], "name": entry["name"], "state": entry["state"], **(extra or {})}


def weights_dict(metrics, vector):
    return None if vector is None or not np.isfinite(vector).all() else {
        m: round(float(v), 6) for m, v in zip(metrics, vector)}


def analyze(metrics, fips, scores, data, weights, top_k):
    """Run all analyses; returns (summary sections, per-county records)."""
    baseline = data["metadata"]["baseline_weights"]
    base = np.array([baseline[m] for m in metrics], dtype=float)
    base = base / base.sum()
    k_main = top_k[0]
    ks = sorted({1, *top_k})
    ref = lambda i, extra=None: county_ref(data, fips, i, extra)  # noqa: E731

    # 1. Pareto
    layers = pareto_layers(scores)
    pareto = {"layer_sizes": {str(l): int((layers == l).sum()) for l in range(1, min(layers.max(), 5) + 1)},
              "layers_total": int(layers.max()),
              "front": [ref(i, {"scores": weights_dict(metrics, scores[i])})
                        for i in np.flatnonzero(layers == 1)]}

    # 2. SMAA (min-max scores) and 5b. Monte Carlo mean rank per normalization
    sm = smaa(scores, weights, ks)
    winners = np.flatnonzero(sm["share"][1] > 0)
    winners = winners[np.argsort(-sm["share"][1][winners], kind="stable")]
    smaa_section = {"rank1_winners": [ref(i, {"rank1_share": round(float(sm["share"][1][i]), 6),
                                              "central_weights": weights_dict(metrics, sm["central"][1][i]),
                                              "rank_at_central_weights": int(sm["rank_at_central"][1][i])})
                                      for i in winners]}

    # 3. Stability
    stability = {}
    for k in ks:
        rows = {}
        for metric, entry in zip(metrics, stability_intervals(scores, base, k)):
            row = {"baseline": round(entry["baseline"], 6), "lower": round(entry["lower"], 6),
                   "upper": round(entry["upper"], 6)}
            for end in ("lower", "upper"):
                pair = entry[f"{end}_pair"]
                row[f"at_{end}"] = None if pair is None else {
                    "leaves": ref(pair[0]), "enters": ref(pair[1])}
            rows[metric] = row
        stability[f"top{k}"] = rows

    # 4-6. Scenarios
    scenarios = scenario_totals(scores, base)
    base_totals = scenarios["baseline"][1]
    base_ranks = ranks_of(base_totals)
    scenario_ranks, scenario_section = {}, {}
    for name, (description, totals, used) in scenarios.items():
        ranks = ranks_of(totals)
        scenario_ranks[name] = ranks
        top = np.flatnonzero(ranks <= k_main)
        top = top[np.argsort(ranks[top], kind="stable")]
        scenario_section[name] = {
            "description": description,
            "weights": weights_dict(metrics, used),
            "kendall_tau_vs_baseline": finite_or_none(kendall_tau_b(totals, base_totals)),
            "spearman_vs_baseline": finite_or_none(spearman(totals, base_totals)),
            **{f"top{k}_jaccard_vs_baseline": round(jaccard(ranks <= k, base_ranks <= k), 6) for k in top_k},
            f"top{k_main}": [ref(i, {"rank": int(ranks[i]), "baseline_rank": int(base_ranks[i])}) for i in top],
        }

    normalization_mc = {"minmax": sm["mean_rank"]}
    for method in NORMALIZATIONS[1:]:
        normalization_mc[method] = monte_carlo(normalize(scores, method), weights, [1])[2]
    mc_base = ranks_of(-normalization_mc["minmax"])
    normalization_section = {
        "metric_std": {method: weights_dict(metrics, normalize(scores, method).std(0)) for method in NORMALIZATIONS},
        "monte_carlo_mean_rank": {method: {
            "spearman_vs_minmax": finite_or_none(spearman(-mean, -normalization_mc["minmax"])),
            **{f"top{k}_jaccard_vs_minmax": round(jaccard(ranks_of(-mean) <= k, mc_base <= k), 6) for k in top_k}}
            for method, mean in normalization_mc.items()},
    }

    all_ranks = np.array([scenario_ranks[name] for name in scenarios])
    in_top = (all_ranks <= k_main).sum(0)
    median_rank = np.median(all_ranks, axis=0)
    needed = (len(scenarios) + 1) // 2
    order = np.lexsort((median_rank, -in_top))
    shortlist = [ref(i, {"scenarios_in_top": int(in_top[i]), "median_scenario_rank": float(median_rank[i]),
                         "worst_scenario_rank": int(all_ranks[:, i].max()), "pareto_layer": int(layers[i]),
                         f"smaa_top{k_main}_share": round(float(sm["share"][k_main][i]), 6),
                         "baseline_rank": int(base_ranks[i])})
                 for i in order if in_top[i] >= needed]

    records = {}
    for i in np.argsort(sm["mean_rank"], kind="stable"):
        record = {"name": data["counties"][fips[i]]["name"], "state": data["counties"][fips[i]]["state"],
                  "scores": weights_dict(metrics, scores[i]), "pareto_layer": int(layers[i]),
                  "mean_rank": round(float(sm["mean_rank"][i]), 4)}
        for k in ks:
            record[f"top{k}_share" if k > 1 else "rank1_share"] = round(float(sm["share"][k][i]), 6)
        record["central_weights"] = {f"top{k}" if k > 1 else "rank1": weights_dict(metrics, sm["central"][k][i])
                                     for k in ks}
        record["scenario_ranks"] = {name: int(r[i]) for name, r in scenario_ranks.items()}
        record[f"scenarios_in_top{k_main}"] = int(in_top[i])
        records[fips[i]] = record

    sections = {"pareto": pareto, "smaa": smaa_section, "stability": stability,
                "scenarios": scenario_section, "normalization": normalization_section,
                "shortlist": {"rule": f"in the top {k_main} in at least {needed} of {len(scenarios)} scenarios, "
                                      "sorted by that count, then median rank", "counties": shortlist}}
    return sections, records


def print_summary(sections, metrics, k_main, out=None):
    out = out or sys.stdout
    p = sections["pareto"]
    print(f"Pareto front: {len(p['front'])} counties (layer sizes {p['layer_sizes']}, "
          f"{p['layers_total']} layers)", file=out)
    print("\nSMAA rank-1 winners (share of draws, central weights "
          + "/".join(m[:4] for m in metrics) + "):", file=out)
    for c in sections["smaa"]["rank1_winners"][:10]:
        w = "/".join(f"{v:.2f}" for v in c["central_weights"].values())
        print(f"  {c['rank1_share']:6.1%}  {c['name']}, {c['state']}  [{w}]", file=out)
    print("\nStability of baseline weights (range keeping the set unchanged):", file=out)
    for k, rows in sections["stability"].items():
        cells = ", ".join(f"{m} {r['lower']:.2f}-{r['upper']:.2f}" for m, r in rows.items())
        print(f"  {k}: {cells}", file=out)
    print(f"\nScenarios (Kendall tau / top-{k_main} Jaccard vs baseline):", file=out)
    for name, s in sections["scenarios"].items():
        tau = "n/a" if s["kendall_tau_vs_baseline"] is None else f"{s['kendall_tau_vs_baseline']:.3f}"
        extra = "" if name not in ("weights_entropy", "weights_critic") else \
            "  weights " + "/".join(f"{v:.2f}" for v in s["weights"].values())
        print(f"  {name:22s} tau {tau}  J {s[f'top{k_main}_jaccard_vs_baseline']:.2f}{extra}", file=out)
    print(f"\nShortlist ({sections['shortlist']['rule']}):", file=out)
    for c in sections["shortlist"]["counties"]:
        print(f"  {c['name']}, {c['state']} ({c['fips']}): {c['scenarios_in_top']} scenarios, "
              f"median rank {c['median_scenario_rank']:g}, worst {c['worst_scenario_rank']}, "
              f"Pareto layer {c['pareto_layer']}, baseline rank {c['baseline_rank']}", file=out)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scores", type=Path, default=RESULTS / "county_scores.json")
    parser.add_argument("--output-dir", type=Path, default=ANALYSES)
    parser.add_argument("--samples", type=int, default=10_000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--alpha", type=float, default=1.0,
                        help="Dirichlet concentration for the SMAA draws (default 1: uniform)")
    parser.add_argument("--top-k", type=int, nargs="+", default=[10, 50],
                        help="Top-K cutoffs; the first is used for the shortlist (default: 10 50)")
    parser.add_argument("--name", help="Optional label appended to the output file name")
    args = parser.parse_args(argv)
    timestamp = datetime.now(timezone.utc)
    path = None
    try:
        if any(k < 1 for k in args.top_k):
            raise ValueError("--top-k values must be at least 1")
        metrics, fips, scores, data = load_scores(args.scores)
        weights = sample_weights(args.samples, args.alpha, len(metrics), args.seed)
        sections, records = analyze(metrics, fips, scores, data, weights, args.top_k)
        metadata = {
            "run_id": run_id(timestamp, args), "name": args.name,
            "generated_utc": timestamp.isoformat(timespec="seconds"),
            "samples": args.samples, "seed": args.seed, "alpha": args.alpha, "top_k": args.top_k,
            "numpy_version": np.__version__, "metrics": metrics,
            "baseline_weights": data["metadata"]["baseline_weights"],
            "counties_analyzed": len(fips),
            "counties_excluded_incomplete": len(data["counties"]) - len(fips),
            "scores_file": Path(args.scores).name,
            "scores_sha256": hashlib.sha256(Path(args.scores).read_bytes()).hexdigest(),
            "order": "counties sorted by Monte Carlo mean rank (min-max scores, best first)",
        }
        args.output_dir.mkdir(parents=True, exist_ok=True)
        path = args.output_dir / f"{metadata['run_id']}.json"
        payload = {"metadata": metadata, **sections, "counties": records}
        with path.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, indent=2, allow_nan=False) + "\n")
    except FileExistsError:
        parser.exit(2, f"error: analysis file already exists: {path}\n")
    except (OSError, ValueError, KeyError) as error:
        parser.exit(2, f"error: {error}\n")
    print_summary(sections, metrics, args.top_k[0])
    print(f"\nAnalyzed {len(fips)} counties; wrote {path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
