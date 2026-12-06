# Weight simulation

There is no observed ground truth for how much each metric should matter, so
instead of choosing one set of weights this simulation asks: **which counties
rank well under almost any weighting?** It is a Monte Carlo
sensitivity analysis (a form of SMAA, Stochastic Multicriteria Acceptability
Analysis) covering FR-7.4 and AC-5 in [`docs/REQUIREMENTS.md`](../docs/REQUIREMENTS.md).

> **Coverage.** Only counties with all four scores are ranked: currently 3,082 of
> 3,117. The rest are 17 counties with centroid issues, one whose grid lacks data
> (US-FLA-HST), and Connecticut's 2023 planning regions (see [TODO.md](../TODO.md)).
> El Centro (plant 389), the only cooling plant of Imperial Irrigation District (`US-CAL-IID`),
> has blank EIA consumption months. By default its annual cooling water is estimated from nearby
> similar plants (`scripts/estimate_cooling_water.py`, `lookups/cooling_water_estimates.csv`).
> Without the estimate, 64 more counties (CISO, WALC, AZPS grids) could not be scored. Every county's `missing` field gives
> the reason. When input data or water rules change, rerun `build_scores.py`;
> earlier sim runs record the hash of the scores they used.

## Run

From the repository root, with the environment from the main README
(`.venv/bin/python` on Mac/Linux, `.venv\Scripts\python` on Windows, or `uv run python`
on either):

```sh
.venv/bin/python simulations/build_scores.py      # step 1: a few minutes
.venv/bin/python simulations/run_simulation.py --name baseline   # steps 2-3: seconds
```

| Script | Options |
|---|---|
| `build_scores.py` | `--data-dir PATH` (default `data/`), `--output PATH`, `--allow-unresolved true\|false` (water only, default `true`), `--cooling-estimates PATH\|none` (water only; estimated annual cooling water for incompletely reported plants; default `lookups/cooling_water_estimates.csv`) |
| `run_simulation.py` | `--samples N` (10000), `--seed S` (42), `--alpha A` (1.0), `--top-k K [K ...]` (10 50), `--name LABEL`, `--scores PATH`, `--output-dir PATH` (default `results/sim_runs/`) |
| `analyze.py` | Same options as `run_simulation.py`; `--output-dir` defaults to `results/analyses/`. The first `--top-k` value sets the shortlist cutoff. About 20 s. |
| `make_report_figures.py` | `--analysis PATH` (default: latest in `results/analyses/`), `--scores PATH`, `--data-dir PATH`. Writes the PNGs in `results/figures/` used by [`results/ANALYSIS.md`](results/ANALYSIS.md); needs the Census 2023 county boundaries. |

The baseline weights come from [`metric_weights.json`](../metric_weights.json).

## Method

1. **Score every county once** (`build_scores.py`). Each dataset is loaded once and
   the functions from `scripts/` are reused, so scores match the per-metric CLIs,
   including each metric's normalization scope. Scores do not depend on weights.
2. **Draw weight sets** (`run_simulation.py`) from a Dirichlet(α, α, α, α)
   distribution. Every draw is four nonnegative weights summing to 1. With α = 1
   every possible weighting is equally likely; α > 1 concentrates draws near equal
   weights, α < 1 favors weightings dominated by one metric.
3. **Rank and summarize.** Each draw's combined score is the weighted sum of the four
   0–1 scores. Counties are ranked per draw (1 = best; tied totals share the best
   rank), and each county's rank distribution over all draws is summarized.

## Outputs (`results/`)

### `county_scores.json`: step 1, every county
Keyed by five-digit county FIPS. Counties are the union of the 2020 (water) and
2023 (other metrics) Census boundaries; Connecticut's planning regions and old
counties therefore appear separately, each incomplete.

```jsonc
"49035": {
  "name": "Salt Lake County", "state": "UT",
  "scores": {"biodiversity": 0.705, "carbon_intensity": 0.213, "water_stress": 0.946, "infrastructure": 0.428},
  "raw":    {"biodiversity": 0.0442, "carbon_intensity": 677, "water_stress": 5.594, "infrastructure": 28.6},
  "assignments": {"biodiversity": "NWPP", "carbon_intensity": "US-NW-PACE", "water_stress": "US-NW-PACE"},
  "complete": true,
  "baseline_total": 0.573,              // combined score with metric_weights.json
  "missing": {"water_stress": "..."}    // only present when a metric is unavailable, with the reason
}
```

`metadata` records the baseline weights, raw units, water settings (including
`water_estimated_cooling_mgal`), ignored unresolved water plants and county coverage per metric.

### `sim_runs/<run id>.json`: steps 2–3, one file per run
Every run of `run_simulation.py` writes its own file, named
`<UTC time>_n<samples>_a<alpha>_s<seed>[_<label>].json`, for example
`20261202T225405Z_n10000_a1_s42_baseline.json`. Earlier runs are never overwritten,
so runs with different settings can be compared side by side.

Each file holds only complete counties, ordered by `mean_rank` (most robust first).

| Field | Meaning |
|---|---|
| `scores` | The four normalized metric scores |
| `baseline_total`, `baseline_rank` | Combined score and rank with `metric_weights.json` |
| `mean_total`, `std_total` | Mean and standard deviation of the combined score over all draws |
| `mean_rank`, `median_rank` | Average and median rank over all draws |
| `rank_p5`, `rank_p95` | 5th and 95th percentile ranks: the county's typical rank range |
| `best_rank`, `worst_rank` | Best and worst rank under any draw |
| `topK_share` | Share of draws placing the county in the top K (e.g. `top10_share`) |

`metadata` records the run id and label, sample count, seed, α, numpy version, county
counts, and the SHA-256 of the `county_scores.json` it was computed from. The weight
draws themselves are not stored: `numpy.random.default_rng(seed).dirichlet([alpha] * 4,
size=samples)` with the same numpy version reproduces them exactly, and the same seed
and inputs reproduce identical results.

## Robustness analyses (`analyze.py`)

`run_simulation.py` answers "how does each county rank across random weights?".
`analyze.py` asks the wider question: which counties stay on top however the scores
are weighted, normalized or combined? It reads the same `county_scores.json` and
writes `results/analyses/<run id>.json`, printing a summary.

| Analysis | Question it answers |
|---|---|
| **Pareto layers** | Which counties no other county matches or beats on all four metrics? Layer 1 is that front, layer 2 the front once layer 1 is removed, and so on. Uses no weights. |
| **SMAA acceptability and central weights** | Over the Dirichlet draws, how often is each county ranked #1 (or in the top K), and what is the average weighting in those draws, i.e. the weights under which it wins? `rank_at_central_weights` checks that it actually wins with them. |
| **Stability intervals** | For each metric, how far can its baseline weight move (other weights rescaled to keep their ratios) before the top-1 or top-K set changes? Computed exactly, since totals are linear in each weight; `at_lower`/`at_upper` name the counties that swap at each end. |
| **Entropy and CRITIC weights** | Data-derived weights. Entropy weights metrics that discriminate more between counties; CRITIC weights metrics that vary more and correlate less with the others. |
| **Normalization sensitivity** | Do results depend on min-max scaling? Compares min-max as delivered, min-max over the complete counties only, percentile rank and z-score, with baseline weights and in the Monte Carlo mean rank. Rank and z-score results equal those from raw values. |
| **Aggregation sensitivity** | Do results depend on the weighted sum? Compares a weighted geometric mean (a zero on any weighted metric gives zero), TOPSIS (distance to ideal and worst points) and the worst single metric (unweighted). |

The last three vary one factor at a time from the baseline (min-max scores,
`metric_weights.json`, weighted sum), giving nine scenarios. Each is compared with
the baseline by Kendall's tau-b, Spearman correlation and top-K Jaccard overlap. Every
county records its rank in each scenario and how many place it in the top K; the
**shortlist** holds counties in the top K in at least half of the scenarios.

Points to keep in mind when reading results:

- Biodiversity and carbon are assigned per grid region (22 and 45 distinct values), so
  counties in one region tie on both and are separated only by water and infrastructure.
- Water scores bunch near 1 (a few extreme counties set the min-max range), so a
  given weight on water moves totals less than the same weight on infrastructure.
  `normalization.metric_std` shows each metric's spread under every normalization.
- The worst-metric rule is effectively a carbon ranking, because carbon is the
  lowest score for most counties; it produces large ties.
- Top-K stability depends on whichever counties sit at position K, so a narrow interval
  can mean only that two counties near the cutoff are close.

## Limitations

- Results describe only the counties with all four scores, and every metric's
  normalization depends on its coverage. Resolving water gaps changes the scores and
  ranks of all counties.
- Weights act on min-max-normalized scores, so a metric's influence also depends on
  its normalization range (for example, the infrastructure distance cutoff).
- Carbon and biodiversity both reflect the grid's generation mix and are likely
  correlated, so weighting them separately may partly double-count grid pollution.
- A uniform distribution over weights is itself an assumption: it treats all
  weightings as equally plausible.
