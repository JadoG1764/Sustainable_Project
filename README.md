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

## Prepare state emissions for FABRIC

Install `requirements.txt` and place `egrid2023_data_rev2.xlsx` and
`egrid2021-draft-nh3-emissions.xlsx` in `data/raw/egrid/`, then run:

```sh
python scripts/prepare_fabric_inputs.py
```

Use `--data-dir /path/to/data` to select a different data directory. The script
writes `data/processed/fabric_state_inputs.csv` with three pollutant rows for each
of the 50 states and DC. Alaska and Hawaii are retained for completeness; a CONUS
map should omit them. Puerto Rico is excluded. Raw and processed data remain
outside Git.

Each row records the source workbook, sheet, field code, year, facility assumptions,
original rate in lb/MWh, converted rate in g/kWh, and estimated annual mass in kg:

```text
annual emissions (kg) = rate (lb/MWh) × 613,200 MWh × 0.45359237 kg/lb
rate (g/kWh) = rate (lb/MWh) × 0.45359237
```

SO₂ is explicitly mapped to FABRIC's `SOx` key as a proxy. The NH₃ source warning
is printed and retained on every NH₃ row, including its actual 2021 source year.
Missing, negative, nonnumeric, or duplicate state rates cause an error rather than
being silently replaced with zero.

The bundled FABRIC operational function expects rates in **g/kWh** and multiplies
by energy itself. These rates and the **613,200,000 kWh** annual energy can feed an
adapted state-specific function. Alternatively, the annual **kg** masses can feed
FABRIC's pollutant characterization step directly. Do not multiply those masses
by energy a second time. This script prepares inputs; it does not run FABRIC or
calculate the OBI score.

## Run FABRIC operational biodiversity calculations

```sh
python scripts/run_fabric_obi.py
```

This reads `data/processed/fabric_state_inputs.csv` and runs the unmodified
`calculate_operational_impacts` and `midpoint_to_endpoint` functions from the
bundled `data/raw/fabric/FABRIC-master.zip`. Only those functions and the constants
and characterization factors they require are loaded, avoiding unrelated HDD
regression and hardware data processing during upstream module import.

The adapter supplies each state's rates to the upstream US-factor lookup. It
fills every year slot with that state's rates to avoid the upstream year-index
ambiguity. The function's linear power path represents the aggregate facility
at 100,000,000 W and 70% load for exactly one year; it does not specify a hardware
inventory. The upstream freshwater ecotoxicity contribution is zero for operations.

Output: `data/processed/fabric_state_biodiversity.csv`, with exactly these columns:

- `US State`: state abbreviation (50 states plus DC).
- `OBI`: summed acidification, eutrophication and freshwater ecotoxicity endpoints,
  in **species·yr for one facility operating year**, using 613,200 MWh per year.
  These are absolute impacts, not normalized suitability scores.

An adjacent `.metadata.json` records source hashes, units, and limitations,
including the draft 2021 NH₃ proxy and SO₂-to-SOx mapping. Use `--input`,
`--fabric-archive`, and `--output` to override the default paths. No additional
dependencies are needed for this step beyond Python's standard library.
