# Sustainable_Project

Research tools for environmentally sustainable datacenter siting.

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

Expected output: `677` (gCO₂eq/kWh for 2023).

Alternatively, use the county name or request detailed JSON:

```sh
.venv/bin/python scripts/carbon_intensity.py "Salt Lake County" --state UT
.venv/bin/python scripts/carbon_intensity.py 49035 --json
```

Use `--data-dir /path/to/data` for another data folder, or `--counties /path/to/counties.zip`
for another Census county boundary file.

### Output

The default output is one number in **gCO₂eq/kWh**. `--json` adds the county,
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
  per state plus DC. OBI is in **species·yr for one facility operating year**;
  lower means less modeled damage. Values are not normalized suitability scores.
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
for a CONUS county. Lower values indicate less water stress; this is not a
normalized suitability score or a datacenter water footprint.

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

The default output is one **AWARE-US factor**. `--json` includes the site and grid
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
