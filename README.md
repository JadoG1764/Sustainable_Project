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
