"""Figures for the analysis write-up (results/ANALYSIS.md).

Reads county_scores.json, the latest analyses/*.json (from analyze.py) and the Census
2023 county boundaries, re-creates the Monte Carlo weight draws from the analysis
metadata, and writes PNGs to results/figures/.

Usage: python simulations/make_report_figures.py [--analysis PATH] [--data-dir PATH]
"""

import argparse
import json
from pathlib import Path
import sys

import geopandas as gpd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm, LogNorm  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402
import numpy as np  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_simulation import RESULTS, competition_ranks, load_scores, sample_weights  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIGURES = RESULTS / "figures"
NON_CONUS = {"02", "15", "60", "66", "69", "72", "78"}

# Colors (validated with the dataviz palette checker; see ANALYSIS.md).
TEXT, MUTED, GRID, NO_DATA = "#191919", "#666666", "#e3e3e3", "#d9d9d9"
METRIC_COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600"]      # categorical slots 1-4
LABELS = {"biodiversity": "Biodiversity", "carbon_intensity": "Carbon",
          "water_stress": "Water stress", "infrastructure": "Infrastructure"}
GOOD_BAD = LinearSegmentedColormap.from_list("bad_good", ["#ef6a3a", "#efefef", "#006b4f"])
POLARITY = LinearSegmentedColormap.from_list("polarity", ["#ec4647", "#efefef", "#257de0"])
RANK = LinearSegmentedColormap.from_list("rank", ["#0e3d7e", "#338ced", "#cce3fd", "#ffffff"])

plt.rcParams.update({
    "font.family": "sans-serif", "font.size": 10, "text.color": TEXT,
    "axes.edgecolor": GRID, "axes.labelcolor": MUTED, "axes.titlesize": 12,
    "axes.titleweight": "bold", "axes.titlelocation": "left", "axes.spines.top": False,
    "axes.spines.right": False, "xtick.color": MUTED, "ytick.color": MUTED,
    "figure.dpi": 100, "savefig.dpi": 200, "savefig.bbox": "tight", "figure.facecolor": "white",
})


def save(fig, name):
    path = FIGURES / name
    fig.savefig(path)
    plt.close(fig)
    print(f"wrote {path}", file=sys.stderr)


def short(entry):
    return f"{entry['name'].replace(' County', '')}, {entry['state']}"


def load_counties(data_dir, data):
    counties = gpd.read_file(data_dir / "raw" / "counties" / "cb_2023_us_county_500k.zip")
    counties = counties[~counties["STATEFP"].isin(NON_CONUS)].to_crs(5070)
    for metric in data["metadata"]["metrics"]:
        counties[metric] = counties["GEOID"].map(
            lambda f, m=metric: (data["counties"].get(f) or {}).get("scores", {}).get(m))
    counties["total"] = counties["GEOID"].map(
        lambda f: (data["counties"].get(f) or {}).get("baseline_total")
        if (data["counties"].get(f) or {}).get("complete") else None)
    states = counties.dissolve("STATEFP")[["geometry"]]
    return counties, states


def draw_map(ax, counties, states, column, norm, legend_label=None, state_color="white", state_width=0.6):
    has = counties[column].notna()
    if (~has).any():
        counties[~has].plot(ax=ax, color=NO_DATA, linewidth=0, hatch="////", edgecolor="#bdbdbd")
    counties[has].plot(ax=ax, column=column, cmap=GOOD_BAD, norm=norm, linewidth=0.05, edgecolor="white")
    states.boundary.plot(ax=ax, color=state_color, linewidth=state_width)
    ax.set_axis_off()
    sm = plt.cm.ScalarMappable(norm=norm, cmap=GOOD_BAD)
    return sm


# ---------------------------------------------------------------- figures

def fig_us_heatmap(counties, states, analysis):
    fig, ax = plt.subplots(figsize=(12, 7.2))
    values = counties["total"].dropna()
    norm = TwoSlopeNorm(vcenter=float(values.median()), vmin=float(values.min()), vmax=float(values.max()))
    sm = draw_map(ax, counties, states, "total", norm)
    bar = fig.colorbar(sm, ax=ax, orientation="horizontal", fraction=0.035, pad=0.02, aspect=50)
    bar.set_label("Combined score, equal weights (gray = national median; green = better, red = worse)")
    bar.outline.set_visible(False)
    top = analysis["scenarios"]["baseline"]["top10"][:5]
    fips = {c["fips"] for c in top}
    pts = counties[counties["GEOID"].isin(fips)].copy()
    pts["pt"] = pts.representative_point()
    for _, row in pts.iterrows():
        ax.plot(row.pt.x, row.pt.y, "o", ms=6, mfc="white", mec=TEXT, mew=1.2)
    ax.annotate("Top 5 (equal weights):\n" + "\n".join(f"{c['rank']}. {short(c)}" for c in top),
                xy=(0.985, 0.02), xycoords="axes fraction", ha="right", va="bottom", fontsize=9,
                bbox=dict(boxstyle="round,pad=0.4", fc="white", ec=GRID))
    ax.legend(handles=[Patch(fc=NO_DATA, ec="#bdbdbd", hatch="////", label=f"Missing a metric ({analysis['metadata']['counties_excluded_incomplete']} counties)")],
              loc="lower left", frameon=False, fontsize=9)
    ax.set_title("Where to site a sustainable datacenter: combined county score")
    save(fig, "01_us_combined_score_map.png")


def fig_metric_maps(counties, states, metrics):
    fig, axes = plt.subplots(2, 2, figsize=(13, 8.4))
    for ax, metric in zip(axes.flat, metrics):
        values = counties[metric].dropna()
        center = float(values.median())
        center = min(max(center, values.min() + 1e-6), values.max() - 1e-6)
        norm = TwoSlopeNorm(vcenter=center, vmin=float(values.min()), vmax=float(values.max()))
        # Black state lines keep borders readable where counties sit at the (light gray) median.
        sm = draw_map(ax, counties, states, metric, norm, state_color=TEXT, state_width=0.5)
        bar = fig.colorbar(sm, ax=ax, orientation="horizontal", fraction=0.04, pad=0.01, aspect=40)
        bar.outline.set_visible(False)
        bar.ax.tick_params(labelsize=8)
        ax.set_title(f"{LABELS[metric]} score (gray = median {center:.2f})", fontsize=11)
    fig.suptitle("The four metric scores (1 = lowest impact, green = better)", x=0.02, ha="left",
                 fontweight="bold", fontsize=13)
    fig.tight_layout()
    save(fig, "02_metric_score_maps.png")


def focus_counties(analysis, n_short=8):
    """Shortlist leaders plus every county that wins at least 1% of draws."""
    picks = [c["fips"] for c in analysis["shortlist"]["counties"][:n_short]]
    picks += [c["fips"] for c in analysis["smaa"]["rank1_winners"] if c["rank1_share"] >= 0.01]
    picks += [c["fips"] for c in analysis["scenarios"]["agg_topsis"]["top10"][:4]]
    return list(dict.fromkeys(picks))


def weight_total_correlation(scores, weights):
    """Pearson r between each metric's weight and each county's total, over the draws (exact)."""
    cov = np.cov(weights, rowvar=False)
    var_total = np.einsum("ij,jk,ik->i", scores, cov, scores)
    numerator = scores @ cov                                  # counties x metrics
    with np.errstate(divide="ignore", invalid="ignore"):
        return numerator / np.sqrt(np.outer(var_total, np.diag(cov)))


def weight_rank_correlation(scores, weights):
    """Pearson r between each metric's weight and each county's rank-goodness (-rank), per county."""
    n, m = scores.shape
    s_r = np.zeros(n)
    s_rr = np.zeros(n)
    s_rw = np.zeros((n, m))
    for start in range(0, len(weights), 1000):
        chunk = weights[start:start + 1000]
        good = -competition_ranks(scores @ chunk.T).astype(float)      # higher = better
        s_r += good.sum(1)
        s_rr += (good ** 2).sum(1)
        s_rw += good @ chunk
    count = len(weights)
    cov = s_rw / count - np.outer(s_r / count, weights.mean(0))
    var_r = s_rr / count - (s_r / count) ** 2
    with np.errstate(divide="ignore", invalid="ignore"):
        return cov / np.sqrt(np.outer(var_r, weights.var(0)))


def draw_corr_panel(ax, matrix, labels, metrics, title, show_labels):
    image = ax.imshow(matrix, cmap=POLARITY, vmin=-1, vmax=1, aspect="auto")
    for (i, j), value in np.ndenumerate(matrix):
        text = "n/a" if not np.isfinite(value) else f"{value:+.2f}"
        ax.text(j, i, text, ha="center", va="center", fontsize=9,
                color="white" if np.isfinite(value) and abs(value) > 0.6 else TEXT)
    ax.set_xticks(range(len(metrics)), [LABELS[m] for m in metrics], fontsize=9)
    ax.set_yticks(range(len(labels)), labels if show_labels else [])
    ax.xaxis.tick_top()
    ax.axhline(len(labels) - 1.5, color="white", lw=3)
    ax.tick_params(length=0)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.set_title(title, pad=30, fontsize=11)
    return image


def fig_weight_correlation(metrics, fips, scores, weights, analysis, data):
    index = {f: i for i, f in enumerate(fips)}
    focus = focus_counties(analysis)
    labels = [short(data["counties"][f]) for f in focus] + [f"All {len(fips):,} counties (median)"]
    panels = []
    for r in (weight_total_correlation(scores, weights), weight_rank_correlation(scores, weights)):
        panels.append(np.array([r[index[f]] for f in focus] + [np.nanmedian(r, axis=0)]))
    fig, (left, right) = plt.subplots(1, 2, figsize=(13, 0.42 * len(labels) + 2.4))
    draw_corr_panel(left, panels[0], labels, metrics, "...with the county's combined score", True)
    image = draw_corr_panel(right, panels[1], labels, metrics, "...with the county's rank (vs. all others)", False)
    bar = fig.colorbar(image, ax=[left, right], fraction=0.025, pad=0.02)
    bar.set_label("Correlation (blue = raising this weight helps the county)")
    bar.outline.set_visible(False)
    fig.suptitle("How each weight affects each county: Pearson r over 10,000 random weightings",
                 x=0.02, ha="left", fontweight="bold", fontsize=13)
    fig.text(0.02, 0.03, "Weights sum to 1, so raising one weight lowers the others. A score correlation of -1 means "
             "the county's total depends on that weight alone\n(e.g. NY counties score ~1 on everything except "
             "carbon). The rank panel shows whether that actually costs the county its position.",
             fontsize=9, color=MUTED, va="top")
    save(fig, "03_weight_vs_score_correlation.png")


def fig_weight_scatter(metrics, fips, scores, weights, analysis, data):
    index = {f: i for i, f in enumerate(fips)}
    winners = analysis["smaa"]["rank1_winners"][:2]
    rng = np.random.default_rng(0)
    sample = rng.choice(len(weights), size=min(1500, len(weights)), replace=False)
    fig, axes = plt.subplots(1, len(metrics), figsize=(14, 3.6), sharey=True)
    for c, color in zip(winners, METRIC_COLORS[:2]):
        totals = scores[index[c["fips"]]] @ weights[sample].T
        for j, ax in enumerate(axes):
            ax.scatter(weights[sample, j], totals, s=8, color=color, alpha=0.35, linewidths=0,
                       label=short(c))
            slope, intercept = np.polyfit(weights[sample, j], totals, 1)
            xs = np.array([0, 1])
            ax.plot(xs, intercept + slope * xs, color=color, lw=2)
    for j, ax in enumerate(axes):
        ax.set_xlabel(f"{LABELS[metrics[j]]} weight")
        ax.set_xlim(0, 1)
        ax.grid(color=GRID, lw=0.6)
        ax.set_axisbelow(True)
    axes[0].set_ylabel("Combined score")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles[:2], labels[:2], loc="upper right", frameon=False, markerscale=2)
    fig.suptitle("The two leading counties: combined score vs. each weight (1,500 of 10,000 draws)",
                 x=0.01, ha="left", fontweight="bold")
    fig.tight_layout()
    save(fig, "04_weight_vs_score_scatter.png")


def fig_smaa(metrics, analysis):
    winners = [c for c in analysis["smaa"]["rank1_winners"] if c["rank1_share"] >= 0.001][:8]
    names = [short(c) for c in winners][::-1]
    shares = [c["rank1_share"] for c in winners][::-1]
    central = np.array([[c["central_weights"][m] for m in metrics] for c in winners])[::-1]
    fig, (left, right) = plt.subplots(1, 2, figsize=(12, 0.45 * len(winners) + 1.8), sharey=True,
                                      gridspec_kw={"width_ratios": [1, 1.3]})
    y = np.arange(len(winners))
    left.barh(y, shares, color=METRIC_COLORS[0], height=0.6)
    for yi, s in zip(y, shares):
        left.text(s + 0.01, yi, f"{s:.1%}", va="center", fontsize=9)
    left.set_yticks(y, names)
    left.set_xlim(0, max(shares) * 1.2)
    left.set_xlabel("Share of random weightings where the county ranks #1")
    left.xaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1))
    left.set_title("Who wins, and how often")
    start = np.zeros(len(winners))
    for j, metric in enumerate(metrics):
        right.barh(y, central[:, j], left=start, color=METRIC_COLORS[j], height=0.6,
                   edgecolor="white", linewidth=2, label=LABELS[metric])
        for yi, (s, w) in enumerate(zip(start, central[:, j])):
            if w >= 0.12:
                right.text(s + w / 2, yi, f"{w:.2f}", ha="center", va="center", fontsize=8, color=TEXT)
        start += central[:, j]
    right.set_xlim(0, 1)
    right.set_xlabel("Average weights in the draws the county wins (central weights)")
    right.set_title("The weighting each winner needs")
    right.legend(ncol=4, loc="upper center", bbox_to_anchor=(0.5, -0.18), frameon=False)
    for ax in (left, right):
        ax.tick_params(axis="y", length=0)
        ax.spines["left"].set_visible(False)
    fig.tight_layout()
    save(fig, "05_smaa_winners_and_central_weights.png")


def fig_stability(metrics, analysis):
    fig, ax = plt.subplots(figsize=(9, 3.8))
    sets = [("top1", "Top 1 unchanged", METRIC_COLORS[0], 0.17), ("top10", "Top 10 unchanged", METRIC_COLORS[1], -0.17)]
    for key, label, color, offset in sets:
        for j, metric in enumerate(metrics):
            row = analysis["stability"][key][metric]
            y = len(metrics) - 1 - j + offset
            ax.plot([row["lower"], row["upper"]], [y, y], color=color, lw=7, solid_capstyle="round",
                    label=label if j == 0 else None)
            ax.text(row["upper"] + 0.015, y, f"{row['lower']:.2f}–{row['upper']:.2f}", va="center",
                    fontsize=8, color=MUTED)
    baseline = analysis["metadata"]["baseline_weights"]
    for j, metric in enumerate(metrics):
        ax.plot(baseline[metric], len(metrics) - 1 - j, "|", color=TEXT, ms=22, mew=2,
                label="Baseline weight (0.25)" if j == 0 else None)
    ax.set_yticks(range(len(metrics)), [LABELS[m] for m in metrics[::-1]])
    ax.set_xlim(0, 1.13)
    ax.set_xticks(np.linspace(0, 1, 6))
    ax.set_xlabel("Weight on this metric (the other three rescaled to keep their ratios)")
    ax.grid(axis="x", color=GRID, lw=0.6)
    ax.set_axisbelow(True)
    ax.tick_params(axis="y", length=0)
    ax.spines["left"].set_visible(False)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.22), ncol=3, frameon=False)
    ax.set_title("How far each weight can move before the leaders change")
    save(fig, "06_weight_stability_intervals.png")


def fig_scenarios(analysis, data):
    focus = focus_counties(analysis)
    names = list(analysis["scenarios"])
    nice = {"baseline": "Baseline", "weights_entropy": "Entropy\nweights", "weights_critic": "CRITIC\nweights",
            "norm_minmax_complete": "Min-max\n(complete)", "norm_rank": "Rank\nnormalized",
            "norm_zscore": "Z-score\nnormalized", "agg_geometric": "Geometric\nmean",
            "agg_topsis": "TOPSIS", "agg_worst_metric": "Worst\nmetric"}
    matrix = np.array([[analysis["counties"][f]["scenario_ranks"][s] for s in names] for f in focus])
    fig, ax = plt.subplots(figsize=(11, 0.45 * len(focus) + 1.8))
    image = ax.imshow(matrix, cmap=RANK, norm=LogNorm(vmin=1, vmax=max(500, matrix.max())), aspect="auto")
    for (i, j), value in np.ndenumerate(matrix):
        ax.text(j, i, str(value), ha="center", va="center", fontsize=8.5,
                color="white" if value <= 12 else TEXT,
                fontweight="bold" if value <= 10 else "normal")
    ax.set_xticks(range(len(names)), [nice.get(n, n) for n in names], fontsize=9)
    ax.set_yticks(range(len(focus)), [short(data["counties"][f]) for f in focus])
    ax.xaxis.tick_top()
    ax.tick_params(length=0)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.axvline(0.5, color="white", lw=3)
    bar = fig.colorbar(image, ax=ax, fraction=0.03, pad=0.02)
    bar.set_label("Rank (log scale; bold = top 10)")
    bar.outline.set_visible(False)
    ax.set_title("Rank of the leading counties under each scenario (one factor changed at a time)", pad=40)
    save(fig, "07_scenario_rank_heatmap.png")


def fig_metric_correlation(metrics, scores):
    ranks = np.argsort(np.argsort(scores, axis=0), axis=0)
    corr = np.corrcoef(ranks, rowvar=False)
    fig, ax = plt.subplots(figsize=(5.6, 4.6))
    image = ax.imshow(corr, cmap=POLARITY, vmin=-1, vmax=1)
    for (i, j), value in np.ndenumerate(corr):
        ax.text(j, i, f"{value:.2f}", ha="center", va="center", fontsize=10,
                color="white" if abs(value) > 0.6 else TEXT)
    ticks = [LABELS[m] for m in metrics]
    ax.set_xticks(range(len(metrics)), ticks, rotation=30, ha="right")
    ax.set_yticks(range(len(metrics)), ticks)
    ax.tick_params(length=0)
    for spine in ax.spines.values():
        spine.set_visible(False)
    bar = fig.colorbar(image, ax=ax, fraction=0.046, pad=0.04)
    bar.outline.set_visible(False)
    ax.set_title("Metrics overlap: Spearman correlation\nbetween county scores", fontsize=11)
    save(fig, "08_metric_correlation.png")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--analysis", type=Path, help="analyze.py output (default: latest in results/analyses/)")
    parser.add_argument("--scores", type=Path, default=RESULTS / "county_scores.json")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    args = parser.parse_args(argv)
    analysis_path = args.analysis or max((RESULTS / "analyses").glob("*.json"))
    analysis = json.loads(analysis_path.read_text(encoding="utf-8"))
    metrics, fips, scores, data = load_scores(args.scores)
    meta = analysis["metadata"]
    weights = sample_weights(meta["samples"], meta["alpha"], len(metrics), meta["seed"])
    FIGURES.mkdir(parents=True, exist_ok=True)
    counties, states = load_counties(args.data_dir, data)
    fig_us_heatmap(counties, states, analysis)
    fig_metric_maps(counties, states, metrics)
    fig_weight_correlation(metrics, fips, scores, weights, analysis, data)
    fig_weight_scatter(metrics, fips, scores, weights, analysis, data)
    fig_smaa(metrics, analysis)
    fig_stability(metrics, analysis)
    fig_scenarios(analysis, data)
    fig_metric_correlation(metrics, scores)
    return 0


if __name__ == "__main__":
    sys.exit(main())
