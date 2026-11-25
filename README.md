# Sustainable_Project
The following is a repository for CS 4962 (Sustainable Computing) final project. It will create a map that combines biodiversity, carbon intensity, and existing infrastructure to find the "best" locations to create datacenters without destroying our enviorment.

## Datacenter assumptions

- Rated facility power: **100 MW**.
- Average load: **70%**, giving an average electricity draw of **70 MW**.
- Operating period: **8,760 hours per year** (a non-leap year).
- Annual electricity consumption: **70 MW × 8,760 h = 613,200 MWh**, or
  **613,200,000 kWh**.
- The 70 MW represents the entire facility's electricity draw; no additional
  power usage effectiveness (PUE) multiplier is applied.
- For the initial FABRIC operational biodiversity work, use **state-level**
  electricity generation emission rates. Multiply each pollutant's output rate
  (lb/MWh) by annual electricity consumption (MWh) to estimate annual emissions.
  Do not multiply the state's total annual emissions by electricity consumption.
- Use NOx and SO₂ rates from `data/raw/egrid/egrid2023_data_rev2.xlsx` (`ST23`).
  NH₃ comes from the draft `egrid2021-draft-nh3-emissions.xlsx` (2021 state data),
  so the initial estimate combines 2023 NOx/SO₂ with a 2021 NH₃ proxy. That draft
  has NH₃ descriptive headers but inconsistent PM2.5 field codes in its 2021
  state sheet; this source uncertainty must remain visible in derived outputs.
- State generation rates are a first approximation to the electricity supplying
  a site. Interstate electricity imports and exports are not modeled here.

These assumptions supersede the earlier zone-level OBI plan in
`docs/REQUIREMENTS.md` for this initial state-level implementation.

## Prepare state emissions for FABRIC

Install `requirements.txt`, place both workbooks in `data/raw/egrid/`, then run:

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
