# Sustainable_Project

Research tools for environmentally sustainable datacenter siting.

The current implementation provides four county metric CLIs, a weighted combined
county score, and a separate static H3 zone/carbon map. Protected-land exclusions,
MoBI habitat scoring, a combined H3 suitability map, and an interactive interface
remain unimplemented. [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md) records the
broader research design; [TODO.md](TODO.md) tracks unresolved water-data work.

## Setup and shared county inputs

Run from the repository root with Python 3.12 (used for validation) and `uv` installed:

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/python -m unittest discover -s tests
```

Raw and processed datasets are ignored by Git and must be supplied separately;
installing dependencies does not download them. The required files are listed
under each metric below. Biodiversity also requires the preparation steps below.
Tests use temporary synthetic data, with optional checks against local files;
no network access is required.

All four metrics resolve county names and five-digit FIPS through
`scripts/county_resolution.py`. Names match Census `NAME` or `NAMELSAD` exactly,
ignoring case and repeated whitespace, and require `--state`. A name such as
Baltimore may identify both a county and a city; use the full Census label or FIPS.
A supplied state must agree with the FIPS. Water uses **2020 boundaries** to match
AWARE-US; the other metrics default to **2023 boundaries**. In particular, changed
Connecticut county equivalents cannot be combined by substituting one vintage's
FIPS for another.

Each metric accepts these flags:

| Flag | Meaning |
|---|---|
| `-h`, `--help` | Show usage and supported options. |
| `--state XX` | Two-letter CONUS state abbreviation; required for county names. |
| `--data-dir PATH` | Data root; defaults to this repository's `data/` directory. |
| `--counties PATH` | Override Census county boundaries, preserving the metric's identifier vintage. |
| `--json` | Include raw values, normalization, and source/mapping details. |

Metric-specific flags are:

| Metric | Flags and defaults |
|---|---|
| Carbon | `--max-distance-km 50` (0 requires polygon containment). |
| Biodiversity | `--input PATH`, `--subregions PATH`, `--multiple-subregions PATH`, `--subregion CODE`, `--max-distance-km 50`. |
| Water | `--plant-counties PATH` (default `lookups/ferc_plant_counties.csv`), `--allow-unresolved true\|false` (default `false`, case-insensitive). |
| Infrastructure | `--min-voltage-kv 115`, `--max-distance-km 50` (both positive). |

`--allow-unresolved` is supported by water stress and the combined-score CLI only;
the former compatibility flag was removed from the other three metrics because it
had no effect. Biodiversity's explicit zero-NH₃ assumption is described below.

## Normalization

Carbon, water, and biodiversity use `(maximum - value) / (maximum - minimum)`,
so 1 represents the lowest impact and 0 the highest. If all values are equal,
all scores are 1. Carbon bounds cover all loaded Electricity Maps zones;
biodiversity bounds cover the 22 CONUS eGRID subregions. Water bounds are calculated
from the combined site and grid result for every county that can be evaluated
with the supplied data and options. Counties with missing or ambiguous zone
assignments or unavailable grid inputs are excluded and counted in JSON; this
calculation can take time. Changing input data or unresolved-plant settings can
change the bounds and scores. Infrastructure already uses a 0–1 suitability
score based on distance: 1 at zero distance and 0 at or beyond the configured
maximum distance (default 50 km). Its output is then min-max normalized using
the observed scores across the loaded CONUS counties. JSON retains both scores.

## County carbon intensity

`scripts/carbon_intensity.py` assigns a CONUS county the **2023 annual,
consumption-based lifecycle carbon intensity** of an Electricity Maps zone.
CONUS includes the 48 contiguous states and DC.

Data sources are Electricity Maps 2023 yearly carbon intensity and zone service-area
boundaries, together with U.S. Census 2023 county boundaries.

### Inputs

Provide a **five-digit county FIPS code**, preserving leading zeros, or a
**county name plus a two-letter state abbreviation**. County equivalents are
supported; use FIPS or the full Census label when a name is ambiguous.

These local files are required and are not included in Git:

```text
data/raw/electricitymaps/carbon_intensity_2023_yearly.json
data/raw/zones/geo.generated.json
data/raw/counties/cb_2023_us_county_500k.zip
```

### Run

Example: get carbon intensity for **Salt Lake County, Utah** (FIPS `49035`):

```sh
.venv/bin/python scripts/carbon_intensity.py 49035
```

The output is a normalized suitability score; use `--json` to see the raw 2023 value (677 gCO₂eq/kWh).

Alternatively, use the county name or request detailed JSON:

```sh
.venv/bin/python scripts/carbon_intensity.py "Salt Lake County" --state UT
.venv/bin/python scripts/carbon_intensity.py 49035 --json
```

Use `--data-dir /path/to/data` for another data folder, or `--counties /path/to/counties.zip`
for another Census county boundary file.

### Output

The default output is a 0–1 suitability score. `--json` includes the raw value in **gCO₂eq/kWh**, normalization bounds, county,
zone, year, units, source paths, source estimation flags, lookup point, assignment
method and distance to the zone. Warnings go to stderr; errors exit with code 2.
No output file is created. Imports are already accounted for in the source value.

### Limitations

- The county inherits the zone at its centroid, or an interior point if the
  centroid lies outside the county. This is a point-based estimate; counties can
  span zones, and the result is not a county-wide weighted average.
- Points outside zone polygons use the nearest zone within **50 km**, with a
  warning. This can identify the wrong supplying grid, especially on islands and
  coasts. Use `--max-distance-km 0` to require a direct polygon match.
- Overlapping zones use the smallest service area, then zone code, with a warning.
  Geographic assignment does not establish utility service.
- Values apply to **2023** and the supplied boundary files. County identifiers must
  match the chosen boundary vintage; 2020 and 2023 Connecticut identifiers differ.

## County biodiversity impact (FABRIC)

`scripts/biodiversity.py` assigns a CONUS county the **Operational Biodiversity
Index (OBI) of its eGRID subregion**, then reports a normalized suitability score.
Higher is better. OBI represents electricity-related pollution from a **100 MW
datacenter at 70% average load**: 70 MW × 8,760 h = **613,200 MWh per year**.
This is total facility consumption; no additional PUE multiplier is applied.

Data sources are EPA eGRID2023 Revision 2 rates and subregion boundaries, 2023 NEI
point emissions and reviewed FRS links, the draft eGRID2021 NH₃ supplement, bundled
FABRIC functions and characterization factors, and U.S. Census 2023 counties.

### Inputs and sources

Provide a **five-digit county FIPS code**, preserving leading zeros, or a
**county name plus a two-letter state abbreviation**, matching the carbon and
infrastructure scripts. The default county boundaries use Census 2023 identifiers.

The preparation step needs these local files, which are ignored by Git:

```text
data/raw/egrid/egrid2023_data_rev2.xlsx
data/raw/egrid/egrid2021-draft-nh3-emissions.xlsx
data/raw/nei/SmokeFlatFile_POINT_20260720.zip
data/raw/fabric/FABRIC-master.zip
```

The emissions sources are:

| FABRIC input | Source and processing |
|---|---|
| SOx | eGRID2023 `SRL23.SRSO2RTA`, using SO₂ as the SOx proxy |
| NOx | eGRID2023 `SRL23.SRNOXRTA` |
| NH₃ | 2023 NEI point-source NH₃ matched to electricity-generation plants; electricity-allocated mass divided by eGRID2023 `SRL23.SRNGENAN` |
| Missing plant NH₃ | Draft eGRID2021 plant output rates scaled by 2023 generation; where unavailable, matched 2021 unit NH₃/heat factors scaled by 2023 unit heat and current CHP allocation |

Download [eGRID2023 Revision 2](https://www.epa.gov/egrid/detailed-data),
the [eGRID2021 NH₃ supplement](https://www.epa.gov/egrid/egrid-related-materials),
and the [2023 NEI point flat file](https://gaftp.epa.gov/air/nei/2023/flat_files/SmokeFlatFile_POINT_20260720.zip)
from EPA. The NEI facility-summary ZIP also present locally is **not used**:
process-level records allow better separation of electricity-related emissions.
The large point CSV is streamed from its ZIP without unpacking it.

NH₃ matching uses exact ORIS plant/unit identifiers or unique EIS unit matches
from the supplement's historical `eGRID-NEI Crosswalk`, checked against current
eGRID units and any supplied ORIS ID. Explicit electric-generation SCC prefixes
`101` and `201` also allow direct ORIS or unique historical EIS facility matches.
Other industrial processes require a generation-unit match; ambiguous facility
crosswalks are not spread across plants. For CHP plants, NEI masses are multiplied
by the eGRID electric allocation factor. Missing allocation can use the 2021
plant-rate fallback; otherwise it remains unresolved.

The optional reviewed process extract below contains the plant-to-EIS links
recovered during the NH₃ research. When present, preparation uses unambiguous
single-facility links for electric-generation SCCs and municipal-waste processes
at MSW plants, then applies the 2023 CHP electricity allocation once. Other
industrial processes and multi-plant links remain unresolved. The CSV is ignored
by Git and is derived from the EPA FRS and 2023 NEI files:

```text
data/processed/fabric_nh3_recovery/verified_local_2023_nh3_processes.csv
```

For a unit-heat fallback, every operating 2023 combustion unit must have exactly
one 2021 NH₃ unit with matching plant code, unit ID, primary fuel, and prime mover.
The 2021 unit emissions per MMBtu are multiplied by 2023 unit heat input; the
current CHP electric allocation factor is then applied once. The result is a
2021-based estimate, not a 2023 measurement. If any unit or CHP allocation is
missing, the fallback remains unresolved.

The county lookup additionally requires:

```text
data/raw/counties/cb_2023_us_county_500k.zip
data/raw/egrid/egrid2023_subregions.zip
data/raw/egrid/egrid2023_multiple_subregions.zip
```

Both EPA boundary files are required so the lookup can flag areas where multiple
subregions may apply. Download them from [EPA's 2023 mapping files](https://www.epa.gov/egrid/egrid-mapping-files),
or save them directly:

```sh
curl -fL https://www.epa.gov/system/files/other-files/2025-01/egrid2023_subregions.zip -o data/raw/egrid/egrid2023_subregions.zip
curl -fL https://www.epa.gov/system/files/other-files/2025-01/egrid2023_multiple_subregions.zip -o data/raw/egrid/egrid2023_multiple_subregions.zip
```

### Prepare subregion results

With dependencies installed as above, prepare the biodiversity inputs and results:

```sh
.venv/bin/python scripts/prepare_fabric_inputs.py
.venv/bin/python scripts/run_fabric_obi.py
```

The first script prepares 22 subregions × 3 pollutants, retaining rates in lb/MWh
and g/kWh, modeled facility emissions in kg, source details, and NH₃ fallback
coverage. The second uses the bundled, unmodified FABRIC operational functions
and characterization factors to calculate OBI and normalize it across those
22 subregions. AK, HI, and Puerto Rico subregions are excluded.

**NH₃ assumption:** plants without a resolved NH₃ value are assigned **zero**
when calculating subregion factors. The current local inputs have 226 such plants
across the 22 subregions. These are missing-data placeholders, not measured zeros;
they can underestimate NH₃ emissions and biodiversity impact. The plant audit
and coverage metadata identify every affected plant and subregion.

Preparation writes these diagnostic files even when NH₃ remains unresolved:

- `data/processed/fabric_nh3_plant_audit.csv`: plant IDs/names, subregions,
  generation, combustion heat, NH₃ source, electricity-allocated mass, and matching
  method. `nh3_source=unresolved` identifies records needing attention.
- `data/processed/fabric_nh3_coverage.json`: per-subregion counts and unresolved
  plant IDs.

After successful preparation and calculation, outputs are:

- `data/processed/fabric_subregion_inputs.csv` and `.metadata.json`: factors,
  source hashes, NH₃ coverage, and the plant-audit hash.
- `data/processed/fabric_subregion_biodiversity.csv`: `subregion`, raw `OBI` in
  **species·yr per facility operating year**, and `normalized_score`.
- `data/processed/fabric_subregion_biodiversity.metadata.json`: model/input/output
  hashes, units, normalization bounds, preparation provenance, and limitations.

The previous `fabric_state_*` files are legacy outputs and are no longer read by
these scripts. Raw and processed data remain ignored by Git. Use `--data-dir` on
preparation, or `--input`, `--fabric-archive`, and `--output` on the OBI calculator
to override paths. Keep the plant audit alongside the prepared inputs/results;
stale or mismatched provenance is rejected.

### Look up a county

Once valid subregion results exist, use a FIPS code or county name:

```sh
.venv/bin/python scripts/biodiversity.py 49035
.venv/bin/python scripts/biodiversity.py "Salt Lake County" --state UT
.venv/bin/python scripts/biodiversity.py 49035 --json
```

Salt Lake County's geographic assignment is **NWPP**. Its score includes the
zero assumption for any unresolved plants in that subregion.

Use `--data-dir /path/to/data` for a different data directory, `--counties` for
another Census boundary file, `--input` for a prepared biodiversity CSV with its
metadata, and `--subregions` / `--multiple-subregions` for EPA boundary overrides.
If the supplying utility establishes a different subregion, explicitly select it:

```sh
.venv/bin/python scripts/biodiversity.py 49035 --subregion NWPP --json
```

### Output and limitations

The default county output is one **0–1 suitability score**. `--json` adds raw OBI,
units, year, normalization bounds, county identifiers, selected and primary
subregions, override status, lookup point, mapping distance/method, multiple-region
flag, boundary repair counts, NH₃ coverage, source paths, and caveats. Warnings go
to stderr; errors exit with code 2. A lookup creates no output file.

- Assignment uses the county's EPSG:5070 centroid, with an interior-point fallback
  if the centroid lies outside the county. Counties may span several subregions;
  this is a point-based proxy rather than a county-wide weighted average.
- Points outside primary boundaries use the nearest subregion within **50 km**,
  with a warning. Use `--max-distance-km 0` to require polygon containment.
  Primary polygon ties use smallest area, then subregion code, with a warning.
- EPA's boundaries are representational. The multiple-subregion layer flags
  potentially ambiguous supply; confirm the utility and use `--subregion` when
  appropriate. Official polygon self-intersections are repaired while preserving
  polygon structure; repair counts are included in JSON.
- Factors describe **regional generation**, not fully traced consumption.
  Electricity imports between subregions and transmission losses are not modeled.
- The NH₃ inventory may omit unreported processes even within matched plants.
  Historical crosswalks and draft **2021** fallback rates and unit heat factors introduce uncertainty;
  fallback masses use 2023 generation or unit heat and are estimates, not 2023 observations.
- Plants with no reported combustion heat and known noncombustion generation,
  storage, or no annual generating activity are treated as having no combustion
  NH₃. Active geothermal plants require NEI or fallback data. Unknown active
  thermal plants remain flagged as unresolved and contribute zero NH₃.
- OBI covers electricity-related pollution, excluding hardware and site habitat
  impacts. It is not the combined OBI/MoBI biodiversity factor. FABRIC assumes
  zero operational freshwater ecotoxicity and uses characterization factors that
  do not capture local ecosystem sensitivity.

## County water stress

`scripts/water_stress.py` calculates **50% site AWARE-US factor + 50% grid factor**
for a CONUS county. The script reports a normalized suitability score; the raw
AWARE-US factor is not a datacenter water footprint.

Data sources are AWARE-US county factors, 2023 EIA cooling-water Summary records,
eGRID2023 plant records, Electricity Maps 2023 power flows and zone boundaries,
FERC/EIA-860 plant mapping evidence, and U.S. Census 2020 counties.

### Inputs

Provide a **five-digit 2020 county FIPS code**, preserving leading zeros, or a
**county name and two-letter state abbreviation**, as with carbon intensity.
Use FIPS or the full Census label for ambiguous county equivalents.

These local files are required and are ignored by Git:

```text
data/processed/aware_us_county_filled.csv
data/raw/eia_cooling_water/Cooling_Boiler_Generator_Data_Summary_2023.xlsx
data/raw/egrid/egrid2023_data_rev2.xlsx
data/raw/electricitymaps/power_breakdown_2023_yearly.json
data/raw/zones/geo.generated.json
data/raw/counties/cb_2020_us_county_500k.zip
```

The EIA **Summary** sheet supplies monthly consumption per cooling system;
generator-level Detail rows are not added, which would double-count shared systems.
eGRID connects cooling plants to county factors and balancing authorities.

`lookups/ferc_plant_counties.csv` is included in Git and locates the 15 cooling
plants absent from eGRID. County and state names come from the **first result row**
of each Plant Code search in the [FERC EIA lookup](https://mbrweb.ferc.gov/SearchlkpEIA/Index),
retrieved November 28, 2026. County FIPS were matched to the supplied AWARE-US
county names. Each row records the FERC EIA result ID, source URL and retrieval date.
The optional `balancing_authority` column supplies explicit assignments for missing
eGRID plants, with source references retained in the mapping:

| Plant codes | Assigned BA | Source |
|---|---|---|
| 57901, 62115 | `CISO` | FERC physical and telemetered BA fields |
| 58557, 59338 | `SRP` | [2023 EIA-860 plant data](https://www.eia.gov/electricity/data/eia860/archive/xls/eia8602023.zip), `2___Plant_Y2023.xlsx`, `Plant` sheet |
| 59784 | `TEPC` | 2023 EIA-860 plant data, balancing-authority field |

The EIA-860 plant workbook used for verification is saved locally at
`data/raw/eia860/2___Plant_Y2023.xlsx`; it is not required at runtime. For plant
59784, the 2023 EIA file lists SRP as operator and TEPC as balancing authority.
The calculation uses TEPC; operator and balancing authority are separate fields.

Two more Git-tracked lookups correct eGRID records, each row with its source:

- `lookups/egrid_county_corrections.csv` fills the **blank eGRID county codes** of five
  cooling plants: 7897, 55271 and 55440 (Autauga, AL, `01001`), 55269 (DeSoto, MS,
  `28033`) and 54081 (Richmond city, VA, `51760`). Each was verified against the
  EIA-860 2023 county name and the plant's coordinates. A correction applies only where
  eGRID's county code is blank; a conflicting eGRID value is an error.
- `lookups/plant_zone_overrides.csv` reassigns a plant's balancing authority when
  Electricity Maps counts its generation in another zone. Asheville (2706) is listed as
  CPLE in eGRID and EIA-860, but Electricity Maps reports its ~3.7 TWh of gas/unknown
  generation in `US-CAR-CPLW`, whose eGRID plants are otherwise solar and batteries, so
  its cooling water is assigned to CPLW. An override applies only while eGRID still
  shows the expected original authority.

### Run

Example: look up water stress for **Salt Lake County, Utah** (FIPS `49035`):

```sh
.venv/bin/python scripts/water_stress.py 49035
```

Alternatively, use the county name and request detailed JSON:

```sh
.venv/bin/python scripts/water_stress.py "Salt Lake County" --state UT --json
```

With the supplied snapshot, the strict Salt Lake lookup above fails because
unresolved plant authorities may affect its direct-import grids. See the
[unresolved plant review](TODO.md) and its linked CSV for the open records.
To omit unresolved grid assignments or missing/incomplete cooling consumption:

```sh
.venv/bin/python scripts/water_stress.py 49035 --allow-unresolved true --json
```

`--allow-unresolved` accepts `true` or `false` (case-insensitive), defaulting to
`false`. When enabled, unresolved plants are omitted from the calculation and
listed in a stderr warning and JSON's `ignored_unresolved_plant_codes`. The result
excludes their water consumption. A missing consumption value or missing monthly
record excludes the **entire plant**, including all of its cooling systems, rather
than using a partial annual total. Missing electricity-source data, nonnumeric or
infinite consumption values, conflicting duplicate records, negative annual plant
totals, and zero total water weights still fail.

Use `--data-dir /path/to/data` for another data folder or `--counties` for county
boundaries matching the AWARE-US identifiers. Use `--plant-counties` to supply a
different verified plant/county mapping, and `--county-corrections` or
`--plant-zone-overrides` to replace the eGRID correction lookups above.

### Outputs

The default output is a 0–1 suitability score. `--json` includes the raw **AWARE-US factor**, normalization bounds and county coverage, the site and grid
components, county, zone, 2023 electricity/cooling reference year, source paths,
water retained after exports, and existing AWARE-US fill methods. No file is
created. Warnings go to stderr; invalid or incomplete inputs exit with code 2
without printing a score.

Grid stress weights plant-county factors by **water consumption**, not withdrawal
or generation. Direct imports use each source zone's reported cooling consumption
per unit of electricity production. Exports remove a proportional share of water
from all sources; this reduces retained water but leaves its weighted factor
unchanged. Imports are traced one hop only. JSON also lists source zones that
contributed zero water and any excluded international imports with their share
of supply.

These data rules apply in both strict and permissive mode:

- **International imports are excluded.** AWARE-US, eGRID and EIA cooling data cover
  only the US, so imports from Canadian or Mexican zones are left out of grid stress,
  with a warning and their share of supply in JSON (for example 2.1% for MISO and
  about 11% for ISO-NE). Water stress therefore reflects only the US share of supply.
- **Zones without cooling plants contribute zero water** only when Electricity Maps
  also reports no thermal or unknown generation for them (coal, gas, oil, nuclear,
  biomass, geothermal or unknown), as for the hydro-only Northwest utilities. This
  follows the exclusion of hydropower (FR-4.4). Any other zone without included
  cooling plants is missing data and fails the grids that rely on it.
- **Negative monthly consumption is treated as a reported correction.** Months are
  summed as reported; only a negative annual plant total is rejected. Seven 2023
  plants report negative months, all with positive annual totals.
- **A shared cooling system listed once per boiler** with identical monthly values is
  counted once (plant 2706, Asheville). Duplicate rows with different values still fail.

### Limitations

- By default, a plant missing from eGRID with an explicit balancing-authority assignment is
  included in that grid's water calculation using its mapped county factor.
  Plants without an explicit assignment block a lookup only when their county overlaps
  the local grid zone or a direct import zone. Unrelated missing plants are
  excluded. County overlap is a conservative relevance screen, not a verified
  plant grid assignment: every intersecting zone is considered for counties that
  span zones. These plants still cannot be included in a related grid's score
  without balancing-authority data. Known plants with unmapped balancing
  authorities use the same screen. Missing county mappings or zone coverage fail
  explicitly because relevance cannot be established.
- Missing consumption values cause an error by default; `--allow-unresolved true`
  omits the affected plants. A plant assigned to a required zone but missing its
  AWARE-US county factor still fails in permissive mode. Conflicting duplicate EIA
  system/month rows still cause errors when required for a lookup. Imperial
  Irrigation District (`US-CAL-IID`) cannot be calculated because its only cooling
  plant (389, El Centro) has blank months; CISO, WALC and AZPS import from it.
- County centroids must lie inside the county and exactly one zone. There is no
  nearest-zone, alternate-point, or overlapping-zone substitution. Plant grid
  membership uses exact eGRID balancing-authority codes matched to zone suffixes;
  it does not trace individual electricity contracts.
- AWARE-US uses **2020 county identifiers**, including older Connecticut counties.
  Its existing neighbor-filled factors are retained, flagged in JSON, and trigger
  a warning. The script performs no new filling or geographic substitution.
- Only reported thermoelectric cooling consumption is included, using the EIA
  total volume field without separating water types. Unreported plants, other
  electricity water uses, and hydropower reservoir evaporation are not modeled.
  Every included cooling system must have 12 valid monthly records; partial-year
  systems are rejected by default or omitted with `--allow-unresolved true`, never
  annualized. Zero total water weights are
  undefined and cause an error.
- Normalization covers only calculable counties, not all CONUS counties. The
  local permissive Salt Lake lookup currently includes **3,026** counties and
  excludes **82**; these counts depend on the input snapshot and options. Scores therefore
  describe the available subset, and resolving gaps can change every county's score.
- Annual source averages and proportional exports approximate the supplied grid
  mix. The fixed 50/50 blend expresses equal importance of site and grid stress,
  not their shares of a datacenter's actual water consumption.

## County infrastructure

`scripts/infrastructure.py` outputs a **0–1 infrastructure suitability score** for a
CONUS county. Higher is better: the score measures proximity to the nearest
qualifying transmission line, using only features explicitly marked **`IN SERVICE`**.

Data sources are the local `Electric_Power_Transmission_Lines` GeoJSON snapshot
and U.S. Census 2023 county boundaries.

### Inputs

Provide a **five-digit county FIPS code**, preserving leading zeros, or a
**county name plus a two-letter state abbreviation**, as with carbon intensity.
County equivalents are supported; use FIPS or the full Census label when ambiguous.

These local files are required and are ignored by Git:

```text
data/raw/transmission/pages/lines_*.geojson
data/raw/counties/cb_2023_us_county_500k.zip
```

All supplied transmission pages are combined. The local snapshot contains 52,244
line features in 27 pages, with WGS84 (`EPSG:4326`) coordinates. The service metadata
in `data/raw/transmission/layer_metadata.json` describes the layer but is not needed
at runtime; its Web Mercator CRS must not be applied to the exported GeoJSON pages.
`Shape__Length` and `SHAPE__Len` are line lengths, not distances to a county.

**Default voltage calculation for the 100 MW facility:** power alone does not
uniquely determine minimum voltage. Three-phase real power obeys
`P = sqrt(3) × V_line-to-line × I × power_factor`. For this screening model, assume
one circuit carrying the full **100 MW** design load, a **600 A current ceiling**,
and **0.95 power factor**:

```text
V_min = 100,000 kW / (sqrt(3) × 600 A × 0.95) = 101.2895 kV
Screening threshold = 115 kV (rounded up to the next common US nominal voltage)
```

The current ceiling and power factor are **chosen modeling assumptions**, not
measurements or limits provided by the transmission data. Under those assumptions,
100 kV requires about 607.74 A and fails the screen; 115 kV requires about 528.47 A.
This replaces the earlier 200 kV default. The README's 70% average load gives
70 MW average demand for annual energy calculations; infrastructure is sized for
the full 100 MW capacity. No additional PUE multiplier is applied.

[NERC's July 2025 large-load white paper, Chapter 2](https://www.nerc.com/globalassets/who-we-are/standing-committees/rstc/whitepaper-characteristics-and-risks-of-emerging-large-loads.pdf)
documents data center connections at 115 and 138 kV as well as the more common
230 kV. It supports treating these as possible connection voltages, but does not
establish 115 kV as a universal minimum for 100 MW. The model's threshold is a
transparent screening assumption; actual service requires a utility study.

### Run

With `.venv` and the GeoPandas dependency set up as for carbon intensity, run from
the repository root:

```sh
.venv/bin/python scripts/infrastructure.py 49035
```

Expected normalized output for **Salt Lake County, Utah**, using the supplied
snapshot and 2023 boundaries: approximately **0.4278328**; JSON also reports the
raw distance suitability score, approximately **0.4278324**.

Alternatively, use the county name or request detailed JSON:

```sh
.venv/bin/python scripts/infrastructure.py "Salt Lake County" --state UT
.venv/bin/python scripts/infrastructure.py 49035 --json
```

Override the minimum line voltage and the distance at which the score reaches zero:

```sh
.venv/bin/python scripts/infrastructure.py 49035 --min-voltage-kv 230 --max-distance-km 100
```

`--min-voltage-kv` defaults to **115 kV** and `--max-distance-km` defaults to
**50 km**. Both accept finite, positive floating-point values. The score formula
uses the chosen distance cutoff in place of 50; the voltage flag changes which
lines qualify, rather than changing the facility's assumed power consumption.

Use `--data-dir /path/to/data` for another data folder or `--counties` for another
Census county boundary file.

### Outputs

The default output is the raw distance suitability score min-max normalized
across all loaded counties, with 1 for an equal range. The **raw** score is:

```text
score = max(0, 1 - distance_to_nearest_qualifying_line_km / 50)
```

Before normalization, a point on a qualifying line scores **1.0**, 25 km away
scores **0.5**, and a point 50 km or farther away scores **0.0**. Distance is
measured to the closest point on
the entire line geometry, including multipart linework. County boundaries and line
coordinates are projected to **EPSG:5070** before measuring distance in meters.
The county's projected centroid is used, with an interior-point fallback if that
centroid lies outside the county, matching the carbon-intensity lookup convention.

`--json` adds county identifiers, raw and normalized scores, normalization bounds,
distance in km, voltage threshold in kV,
distance cutoff, nearest line ID and voltage, qualifying-feature count, lookup
point, point-selection method, projection and source paths. Tied nearest lines use
the lowest `OBJECTID_1`. No output file is created. Invalid inputs or an empty set
of qualifying lines exit with code 2 without printing a score; absent coverage is
not silently assigned zero.

### Limitations

- Only features whose `STATUS` is exactly **`IN SERVICE`** count. Features marked
  `NOT AVAILABLE`, `INACTIVE`, `UNDER CONSTRUCTION` or `PROPOSED`, or with missing
  status values, are excluded. This deliberately omits potentially operational
  lines whose service status has not been confirmed in the snapshot and can
  increase measured distances or reduce scores.
- DC lines are excluded using both `TYPE` and `VOLT_CLASS`. Missing, nonnumeric,
  nonfinite, zero or negative voltage values are excluded. Voltage must meet the
  threshold inclusively. The default filters retain **39,391 features** in the
  supplied snapshot; features are line segments, not necessarily distinct circuits.
- Voltage does not establish spare capacity, conductor ampacity, transformer
  capacity, redundancy, utility willingness to connect, or interconnection cost.
  The 600 A/0.95 assumptions cannot verify that a particular line can serve 100 MW.
  Different assumptions can require a different minimum voltage.
- County reference points are spatial proxies for a future site. The score is not
  an average over the county or its best possible site; lines crossing another part
  of a large county can still be far from its reference point.
- EPSG:5070 gives an approximate planar distance across CONUS, not an exact
  geodesic distance or a routed connection length. Terrain, rights of way,
  substations, permitting and construction routes are not modeled.
- Results reflect the supplied transmission snapshot, not verified current grid
  conditions or a guaranteed 2023 in-service inventory. Missing pages or omitted
  lines can change results. County identifiers must match the boundary vintage;
  Alaska, Hawaii and territories are excluded, as in carbon intensity.

## Combined county suitability score

Combine the four normalized metric scores using the weights in `metric_weights.json`:

```bash
.venv/bin/python scripts/county_combined_score.py 49035
.venv/bin/python scripts/county_combined_score.py "Salt Lake County" --state UT --allow-unresolved true
```

The weights default to equal values and can be changed to any finite,
nonnegative values with a finite, positive total. The script divides by their
total, so they need not sum to one. The unresolved-input option is forwarded only
to water stress. Warnings and errors go to stderr, separately from the combined
score on stdout.

The combined CLI accepts `county`, `--state`, `--allow-unresolved true|false`, and
`--help`; it uses each metric's default data paths and prints one weighted score.
It does not accept the individual metrics' path overrides or `--json`. All four
metrics run even if a weight is zero. A failed metric prevents a combined result;
with the current local snapshot, Salt Lake requires `--allow-unresolved true`.
Counties must exist in both the 2020 and 2023 county datasets.

## Supporting data and map tools

These scripts operate independently of the county combined score:

| Script | Usage and outputs |
|---|---|
| `fill_aware_us.py` | `[data_dir]` (default `./data`); reads `raw/aware_us/AWARE_US_CF.xlsx` and 2020 counties, writes `processed/aware_us_county_filled.csv`. |
| `prepare_fabric_inputs.py` | `--data-dir PATH`; writes subregion factors, metadata, and the NH₃ plant audit/coverage. |
| `run_fabric_obi.py` | `--input PATH`, `--fabric-archive PATH`, `--output PATH`; defaults to the paths in the biodiversity section. |
| `collect_fabric_nh3_candidates.py` | `--data-dir PATH`; reads `plant_recovery_review.csv` and `verified_local_2023_nh3_processes.csv` in `processed/fabric_nh3_recovery/`, writes research candidate CSVs and metadata there. |
| `zone_map.py` | `[data_dir] [h3_resolution]` (defaults `./data`, `6`); writes `processed/h3_res<R>_zones.parquet` and `processed/zone_map_res<R>.png`. |

For example, prepare county water factors or rebuild the standalone static map:

```sh
.venv/bin/python scripts/fill_aware_us.py data
.venv/bin/python scripts/zone_map.py data 6
```

The gap-fill utility propagates means from touching counties, then uses the three
nearest known county centroids for remaining gaps; it fills annual and monthly
columns and records the method. These inferred factors carry no measured local
coverage guarantee. The map assigns uncovered cell centers to the nearest zone
without the county carbon CLI's 50 km limit, and displays carbon alongside zone
assignments; it does not apply land exclusions or combine the four metrics.
Research NH₃ candidate tables require separate local review inputs and are not
automatically substituted into production biodiversity data.
