# Datacenter siting: which counties are robustly best?

*Analysis of 3,018 CONUS counties with all four scores (biodiversity, carbon, water stress,
infrastructure). Run `20261203T180335Z_n10000_a1_s42`; figures in [`figures/`](figures/).*

**Question.** We have no ground truth for how much each metric should matter, so instead of
picking one set of weights we tested which counties stay on top across 10,000 random
weightings, 9 alternative scoring methods, and with no weights at all.

## Findings

1. **Upstate New York is the robust answer.** Chenango County ranks #1 in 56% of random
   weightings and in 6 of 9 scoring methods. Chenango, Oneida, Genesee and Wyoming make the top 10 in 7 of 9
   methods, and all ten of the baseline top 10 are NY counties
   ([fig 1](figures/01_us_combined_score_map.png), [fig 7](figures/07_scenario_rank_heatmap.png)).
   NY wins on clean grid power (biodiversity score 1.0), low water stress and dense
   high-voltage lines ([fig 2](figures/02_metric_score_maps.png)).
2. **Washington hydro is the only real alternative, and carbon weight decides between them.**
   Grant WA (27%) and Chelan WA (12%) win almost all remaining draws, but only when carbon
   carries 0.39–0.53 of the weight ([fig 5](figures/05_smaa_winners_and_central_weights.png)).
   The handover is sharp: Chenango stays #1 while carbon weight is **below ~0.30**
   ([fig 4](figures/04_weight_vs_score_scatter.png), [fig 6](figures/06_weight_stability_intervals.png)).
3. **The equal-weight result is stable.** The top 10 does not change while biodiversity is
   0.21–1.0, carbon 0–0.29, water 0–0.77 or infrastructure 0.03–0.47. Data-derived weights
   (entropy: 0.38/0.20/0.09/0.34; CRITIC: 0.30/0.16/0.21/0.34) give the **identical** top 10.
4. **Only 33 counties are Pareto-optimal** (no county beats them on every metric). Whatever weights
   are chosen, the #1 county comes from this set; it includes Chenango, Oneida and Oswego NY.
5. **The scoring method matters more than the weights.** A geometric mean keeps the same top 10,
   but percentile-rank normalization keeps only 25% of it, z-scores 54%, and TOPSIS 0% (it ranks
   Washington and Oregon first). The "worst metric" rule is effectively a carbon ranking.
6. **Water stress barely changes rankings.** Raising the water weight moves scores (median r = +0.59)
   but hardly moves anyone's rank (median r = +0.10), because most counties score ~1 on water
   ([fig 3](figures/03_weight_vs_score_correlation.png)). Infrastructure is the weight that
   reorders counties most.
7. **Carbon, biodiversity and water overlap** (Spearman 0.39–0.46,
   [fig 8](figures/08_metric_correlation.png)): all three partly reflect the grid's generation
   mix, so equal weights give "grid cleanliness" more than its nominal share. Infrastructure is nearly independent.

## Caveats

- 99 counties lack a metric (mostly CA/AZ grids that depend on Imperial Irrigation District, plus
  Connecticut) and are not ranked (hatched on the maps).
- Biodiversity and carbon are assigned per grid region (22 and 45 distinct values), so whole
  regions tie on them; county-level differences come only from water and infrastructure.
- Ranks below ~20 are fragile: the top-50 set changes with a ±0.01 weight shift because many
  counties sit close together there.

## Recommendation

Shortlist **Chenango, Oneida, Genesee and Wyoming (NY)**: top 10 in 7 of 9 methods. Keep **Grant
(WA)** as the low-carbon alternative. The decision to make is a policy one: *should
carbon carry more than ~30% of the weight?* If yes, Washington; if no, upstate New York. Before
finalizing, consider rank or log-scaled normalization for water so it can influence rankings.

<sub>Regenerate: `python simulations/analyze.py` then `python simulations/make_report_figures.py`.
Map colors: red = worse, green = better, gray = national median (colors adjusted so
colorblind readers can tell red from green).</sub>
