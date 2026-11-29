# Sustainable_Project

Research tools for environmentally sustainable datacenter siting.

## Normalization

Carbon, water, and biodiversity use `(maximum - value) / (maximum - minimum)`,
so 1 represents the lowest impact and 0 the highest. If all values are equal,
all scores are 1. Carbon bounds cover all loaded Electricity Maps zones;
biodiversity bounds cover all 50 states and DC. Water bounds are calculated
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

With `uv` installed, run from the repository root:

```sh
uv venv .venv
uv pip install --python .venv/bin/python geopandas==1.2.0
```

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

## State biodiversity impact (FABRIC)

Use this script to calculate the **Operational Biodiversity Index (OBI)** for a **100 MW datacenter
at 70% average load**: 70 MW × 8,760 h = **613,200 MWh per year**. This represents
total facility consumption; no additional PUE multiplier is applied.

### Inputs

These local files are required and are not included in Git:

```text
data/raw/egrid/egrid2023_data_rev2.xlsx
data/raw/egrid/egrid2021-draft-nh3-emissions.xlsx
data/raw/fabric/FABRIC-master.zip
```

The scripts use state-level NOx, SO₂ and NH₃ electricity emission rates and the
bundled FABRIC operational functions and characterization factors.

### Run

With `uv` and `.venv` set up as above, run from the repository root:

```sh
uv pip install --python .venv/bin/python openpyxl==3.1.5
.venv/bin/python scripts/prepare_fabric_inputs.py
.venv/bin/python scripts/run_fabric_obi.py
```

The first script prepares pollutant rates and annual masses; the second calculates
OBI. Use `--data-dir` on the first script or `--input`, `--fabric-archive` and
`--output` on the second to override default paths.

### Outputs

- `data/processed/fabric_state_inputs.csv`: pollutant rates in lb/MWh and g/kWh,
  annual emissions in kg, facility assumptions and source details.
- `data/processed/fabric_state_biodiversity.csv`: `US State` and `OBI`, with one row
  per state plus DC, with raw `OBI` in **species·yr for one facility operating year**
  and a 0–1 `normalized_score`.
- `data/processed/fabric_state_biodiversity.metadata.json`: source hashes, units
  and limitations.

Outputs cover all 50 states and DC; omit Alaska and Hawaii for CONUS mapping.
Puerto Rico is excluded. Raw and processed data are ignored by Git.

### Limitations

- NOx and SO₂ rates are from **2023**; NH₃ uses a **draft 2021 proxy** whose
  descriptive headers say NH₃ but field codes say PM2.5. This uncertainty is
  flagged in the outputs.
- SO₂ is used as a proxy for FABRIC's SOx input.
- State generation averages do not account for interstate electricity trade or
  differences between locations within a state.
- OBI covers electricity-related pollution, excluding hardware and site habitat
  impacts. FABRIC assumes zero operational freshwater ecotoxicity and uses
  characterization factors that do not capture local ecosystem sensitivity.

## County water stress

`scripts/water_stress.py` calculates **50% site AWARE-US factor + 50% grid factor**
for a CONUS county. The script reports a normalized suitability score; the raw
AWARE-US factor is not a datacenter water footprint.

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

### Run

With `uv` and `.venv` set up as above, run from the repository root:

```sh
uv pip install --python .venv/bin/python openpyxl==3.1.5
```

Example: look up water stress for **Salt Lake County, Utah** (FIPS `49035`):

```sh
.venv/bin/python scripts/water_stress.py 49035
```

Alternatively, use the county name and request detailed JSON:

```sh
.venv/bin/python scripts/water_stress.py "Salt Lake County" --state UT --json
```

To exclude plants whose county/grid assignment or EIA consumption is missing:

```sh
.venv/bin/python scripts/water_stress.py 49035 --allow-unresolved true --json
```

`--allow-unresolved` accepts `true` or `false` (case-insensitive), defaulting to
`false`. When enabled, unresolved plants are omitted from the calculation and
listed in a stderr warning and JSON's `ignored_unresolved_plant_codes`. The result
excludes their water consumption. A missing consumption value or missing monthly
record excludes the **entire plant**, including all of its cooling systems, rather
than using a partial annual total. Missing electricity-source data, malformed or
negative consumption values, duplicate records, and zero total water weights still
fail.

Use `--data-dir /path/to/data` for another data folder or `--counties` for county
boundaries matching the AWARE-US identifiers. Use `--plant-counties` to supply a
different verified plant/county mapping. Run tests with:

```sh
.venv/bin/python -m unittest discover -s tests
```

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
unchanged. Imports are traced one hop only.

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
  omits the affected plants. Duplicate EIA system/month rows and Canadian imports
  without source data still cause errors when required for a lookup.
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
- Annual source averages and proportional exports approximate the supplied grid
  mix. The fixed 50/50 blend expresses equal importance of site and grid stress,
  not their shares of a datacenter's actual water consumption.

## County infrastructure

`scripts/infrastructure.py` outputs a **0–1 infrastructure suitability score** for a
CONUS county. Higher is better: the score measures proximity to the nearest
qualifying transmission line, using only features explicitly marked **`IN SERVICE`**.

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

Expected output for **Salt Lake County, Utah**, using the supplied snapshot and
2023 county boundaries: `0.42783243474674626` (approximately **0.4278324**).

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
Census county boundary file. Run tests with:

```sh
.venv/bin/python -m unittest discover -s tests
```

### Outputs

The default output is one floating-point **score between 0 and 1**, calculated as:

```text
score = max(0, 1 - distance_to_nearest_qualifying_line_km / 50)
```

A point on a qualifying line scores **1.0**, 25 km away scores **0.5**, and a point
50 km or farther away scores **0.0**. Distance is measured to the closest point on
the entire line geometry, including multipart linework. County boundaries and line
coordinates are projected to **EPSG:5070** before measuring distance in meters.
The county's projected centroid is used, with an interior-point fallback if that
centroid lies outside the county, matching the carbon-intensity lookup convention.

`--json` adds county identifiers, score, distance in km, voltage threshold in kV,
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
