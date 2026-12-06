# TODO

## Resolve water-stress plant/grid assignments

Reviewed against the local 2023 EIA cooling Summary, eGRID2023 plant sheet,
Electricity Maps annual power data, and the
[plant/county lookup CSV](lookups/ferc_plant_counties.csv) on November 29, 2026.
The [full unresolved-input CSV](lookups/water_stress_unresolved_plants.csv) is a
review snapshot with plant names, codes, counties, issue categories, and observed
months for incomplete systems; it is not read by the metric. It contains 232 CONUS
plants with at least one issue: 10 missing authority assignments, four unmapped
authorities, five missing eGRID county codes, 209 with blank consumption cells,
and 20 with incomplete system months (categories overlap). Whitespace-only
consumption cells count as missing, even when spreadsheet readers do not mark
them as null. The snapshot uses the raw workbooks and existing mapping; it does
not assert that every plant affects every county lookup.

The runtime plant/county CSV tracks 15 cooling plants absent from eGRID; all have county mappings,
but only five have explicit balancing-authority assignments. The remaining ten
are listed below. Blank authority fields mean unknown, not zero water use.

| Plant code | State | County | 2020 county FIPS |
|---|---|---|---|
| 1393 | LA | Calcasieu | 22019 |
| 7512 | TX | Bexar | 48029 |
| 10789 | TX | Orange | 48361 |
| 55098 | TX | Hidalgo | 48215 |
| 55545 | TX | Hidalgo | 48215 |
| 56565 | LA | Caddo | 22017 |
| 57664 | NY | Queens | 36081 |
| 58215 | NC | Wayne | 37191 |
| 58697 | NC | New Hanover | 37129 |
| 62116 | CA | Orange | 06059 |

- [ ] Verify each plant's identity and **2023 balancing authority** using its EIA
  plant code in the local `data/raw/eia860/2___Plant_Y2023.xlsx` (`Plant` sheet).
  Check the CSV's existing FERC result references if EIA is absent or conflicting;
  distinguish operator/owner from physical or telemetered balancing authority.
- [ ] Add verified values to `balancing_authority`, with `ba_source_url`,
  `ba_record_id`, and `ba_note` recording the workbook/row or FERC relationship,
  applicable year, and any uncertainty. Preserve five-digit county FIPS and
  verify the existing first-result county match against the plant identity.
- [ ] Check that each authority matches an available Electricity Maps zone suffix.
  Do not infer grid supply solely from county overlap or choose a nearby zone.

Four **additional** cooling plants are present in eGRID but have authority codes
that do not match the available power-data zone suffixes:

| Plant code | eGRID authority | County FIPS |
|---|---|---|
| 55282 | DEAA | 04013 |
| 55124 | GRIF | 04015 |
| 55372 | HGMA | 04013 |
| 55103 | AVRN | 41035 |

- [ ] Review these authority/service-area relationships for 2023. If evidence
  supports mapping to another modeled zone, add a sourced row to
  `lookups/plant_zone_overrides.csv` (eGRID BA, assigned BA, source) with tests.
  Adding these rows to the absent-plant CSV alone will not override their eGRID
  authorities.
  If a distinct zone is needed, obtain its annual production/import/export and
  cooling-water data before including it.
- [x] Resolve the five missing eGRID county codes using verified EIA-860/FERC
  locations and 2020 FIPS. Done 2026-12-02: `lookups/egrid_county_corrections.csv`
  fills plants 7897, 55271, 55440 (Autauga, AL), 55269 (DeSoto, MS) and 54081
  (Richmond city, VA), verified against EIA-860 2023 county names and coordinates.
- [ ] Imperial Irrigation District (`US-CAL-IID`): its only cooling plant, 389
  (El Centro), has blank consumption months, so IID and the zones importing from it
  (CISO, WALC, AZPS; 64 counties) cannot be calculated. Seek corrected EIA values.
  Interim decision (2026-12-05): the weight simulation (`simulations/build_scores.py`)
  uses an estimate for plant 389 by default: the median gal/MWh of 18 nearby closed-cooling
  gas plants × eGRID generation = 262 MG (`scripts/estimate_cooling_water.py`, which falls
  back to the national 80th percentile when fewer than 3 peers are nearby). The plant's
  reported months add up to ~2,420 MG, with blanks only in idle months. One steam unit's
  ~14,000 gal/MWh looks like a reporting error, so check it with EIA. The strict
  per-county water CLI is unchanged.
- [ ] Review `lookups/plant_zone_overrides.csv` if newer data changes it: Asheville
  (2706) is CPLE in eGRID/EIA-860, but its generation appears in Electricity Maps'
  `US-CAR-CPLW`, so its cooling water is assigned to CPLW (decided 2026-12-02).
- [ ] Review blank cooling-consumption cells and incomplete system months in the
  full audit CSV against EIA Summary records and plant/system operating dates.
  Seek corrected reported consumption; do not interpret blank months as zero or
  annualize partial years. Retired or newly commissioned systems may explain
  partial coverage, but changing the 12-month policy requires an explicit modeling
  decision and tests. Refresh this dated audit when the inputs change.
- [ ] Re-run strict water-stress lookups for affected local and direct-import
  grids and the full test suite. Verify each restored plant has all 12 monthly
  records per cooling system and contributes its full annual consumption once;
  test that unrelated unresolved plants do not block a lookup. Compare JSON
  coverage and ignored plant codes with `--allow-unresolved true` results.

Until resolved, county/zone intersections conservatively determine whether these
plants could affect a requested grid or its direct imports. Relevant plants block
strict lookup; `--allow-unresolved true` excludes unresolved plants and warns.
This changes coverage, normalization bounds, and potentially rankings. Do not
replace unknown consumption with zero. Missing/incomplete cooling data are a
separate validation concern and can also exclude an entire plant in permissive
mode. The biodiversity NH3 audit is a separate unresolved-data list.
