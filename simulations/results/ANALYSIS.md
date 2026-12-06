# Datacenter siting: which counties are robustly best?

*Analysis of 3,082 CONUS counties with all four scores (biodiversity, carbon, water stress,
infrastructure). Run `20261206T034634Z_n10000_a1_s42`; figures in [`figures/`](figures/).*

**Water assumption.** El Centro (plant 389), the only cooling plant of Imperial Irrigation District
(`US-CAL-IID`), has blank EIA consumption in some months, which previously left 64 counties on the
CISO, WALC and AZPS grids (CA, AZ, NM, UT) without a water score. Its cooling water is now
**estimated from similar plants nearby**: 241 gal/MWh, the median of 18 gas plants within 400 km with
closed-loop cooling and complete 2023 reports, × its 1.09 TWh of 2023 generation = **262 million
gallons** (`scripts/estimate_cooling_water.py`, `lookups/cooling_water_estimates.csv`). Those
counties now enter the ranking (3,018 → 3,082). No other county's water score changes, because the
water min-max range is unchanged. The earlier run without the estimate is
`20261203T180335Z_n10000_a1_s42`. Counting El Centro as zero instead gave the same top results.
The only difference: the two counties on IID's own grid scored 0.245 on water instead of 0.011.

**Question.** We have no ground truth for how much each metric should matter, so instead of
picking one set of weights we tested which counties stay on top across 10,000 random
weightings, 9 alternative scoring methods, and with no weights at all.

## Findings

1. **Upstate New York is the robust answer.** Chenango County ranks #1 in 56% of random
   weightings and in 6 of 9 scoring methods. Chenango, Oneida, Genesee, Wyoming and Columbia make the top 10 in 7 of
   9 methods, and all ten of the baseline top 10 are NY counties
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
   (entropy: 0.37/0.20/0.10/0.34; CRITIC: 0.29/0.16/0.22/0.33) give the **identical** top 10.
4. **Only 36 counties are Pareto-optimal** (no county beats them on every metric). Whatever weights
   are chosen, the #1 county comes from this set; it includes Chenango, Oneida and Oswego NY. Three of
   the newly scored California counties (Lake, Napa, Sutter) join the front, giving five CA counties in
   it with Sacramento and Shasta.
5. **The newly scored counties do not change the answer.** None of the 64 reaches the top 10 in more than
   0.1% of random weightings (Napa CA, top 50 in 11%). In the scoring methods, they reach the top 10
   only under the worst-metric rule. That rule is effectively a carbon ranking,
   so 27 California CISO counties tie inside its top 10. Under equal weights the best of them is
   Napa CA at rank #334. California's grid scores well on carbon and biodiversity, but its counties have high
   site water stress (water scores 0.01–0.74, against ~1 for most counties)
   ([fig 2](figures/02_metric_score_maps.png)).
6. **The scoring method matters more than the weights.** A geometric mean keeps the same top 10,
   but percentile-rank normalization keeps only 25% of it, z-scores 54%, and TOPSIS 0% (it ranks
   Washington and Oregon first). The "worst metric" rule is effectively a carbon ranking.
7. **Water stress barely changes rankings.** Raising the water weight moves scores (median r = +0.59)
   but hardly moves anyone's rank (median r = +0.14), because most counties score ~1 on water
   ([fig 3](figures/03_weight_vs_score_correlation.png)). Infrastructure is the weight that
   reorders counties most.
8. **Carbon, biodiversity and water overlap** (Spearman 0.33–0.48,
   [fig 8](figures/08_metric_correlation.png)): all three partly reflect the grid's generation
   mix, so equal weights give "grid cleanliness" more than its nominal share. Infrastructure is nearly independent.

## Caveats

- 35 counties lack a metric (Connecticut's boundary change and county centroids that fall outside the
  county or in more than one grid zone) and are not ranked (hatched on the maps).
- El Centro's water is an estimate, not reported data. Its own reported months add up to ~2,420 MG
  (~9× the estimate), and the blank months are the months each unit was idle. But one 68 MW steam
  unit reports ~14,000 gal/MWh, which looks like a reporting error. Results are insensitive to the
  value: only the 2 counties on IID's grid move noticeably, and none is near the top. Run
  `build_scores.py --cooling-estimates none` for reported data only.
- Biodiversity and carbon are assigned per grid region (22 and 45 distinct values), so whole
  regions tie on them; county-level differences come only from water and infrastructure.
- Ranks below ~20 are fragile: the top-50 set changes with a ±0.01 weight shift because many
  counties sit close together there.

## Recommendation

Shortlist **Chenango, Oneida, Genesee, Wyoming and Columbia (NY)**: top 10 in 7 of 9 methods. Keep **Grant
(WA)** as the low-carbon alternative. The decision to make is a policy one: *should
carbon carry more than ~30% of the weight?* If yes, Washington; if no, upstate New York. Before
finalizing, consider rank or log-scaled normalization for water so it can influence rankings.

<sub>Regenerate: `python simulations/build_scores.py`, `python simulations/analyze.py`, then `python simulations/make_report_figures.py`.
Map colors: red = worse, green = better, gray = national median (colors adjusted so
colorblind readers can tell red from green).</sub>
