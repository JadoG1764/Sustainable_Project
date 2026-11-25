"""Prepare state electricity pollutant rates and annual masses for FABRIC OBI.

Run: python scripts/prepare_fabric_inputs.py [--data-dir data]
Requires openpyxl from requirements.txt. Raw workbooks are never modified.
"""

import argparse
import csv
import math
import warnings
from pathlib import Path

from openpyxl import load_workbook


CAPACITY_MW = 100
AVERAGE_LOAD = 0.70
HOURS_PER_YEAR = 8760
ANNUAL_ENERGY_MWH = CAPACITY_MW * AVERAGE_LOAD * HOURS_PER_YEAR
KG_PER_LB = 0.45359237
STATES = set(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN "
    "MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT "
    "VA WA WV WI WY DC".split()
)
NH3_NOTE = (
    "Draft 2021 NH3 proxy for 2023; descriptive headers identify NH3 but "
    "the state-sheet field codes are STPM25AN/STPM25RTA; not independently verified"
)


def read_state_rates(path, sheet, year, columns, descriptive_headers=None):
    """Select by field code, explicitly checking the draft NH3 header mismatch."""
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = workbook[sheet].iter_rows(values_only=True)
        descriptions = next(rows)
        codes = next(rows)
        indexes = {name: codes.index(code) for name, code in columns.items()}
        if descriptive_headers:
            for name, expected in descriptive_headers.items():
                if descriptions[indexes[name]] != expected:
                    raise ValueError(f"{path.name}/{sheet}: unexpected {name} header")
        result = {}
        for row in rows:
            if row[indexes["year"]] is None:
                continue  # The draft NH3 sheet has thousands of trailing blank rows.
            state = row[indexes["state"]]
            if state not in STATES:
                continue
            if row[indexes["year"]] != year:
                raise ValueError(f"{path.name}/{sheet}: unexpected year for {state}")
            if state in result:
                raise ValueError(f"{path.name}/{sheet}: duplicate state {state}")
            rates = {}
            for pollutant in columns:
                if pollutant in {"year", "state"}:
                    continue
                value = row[indexes[pollutant]]
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValueError(f"{path.name}: missing/non-numeric {pollutant} for {state}")
                if not math.isfinite(value) or value < 0:
                    raise ValueError(f"{path.name}: invalid {pollutant} for {state}: {value}")
                rates[pollutant] = float(value)
            result[state] = rates
        if missing := STATES - result.keys():
            raise ValueError(f"{path.name}/{sheet}: missing states: {sorted(missing)}")
        return result
    finally:
        workbook.close()


def prepare_inputs(data_dir):
    raw_dir = data_dir / "raw" / "egrid"
    egrid_path = raw_dir / "egrid2023_data_rev2.xlsx"
    nh3_path = raw_dir / "egrid2021-draft-nh3-emissions.xlsx"
    rates_2023 = read_state_rates(
        egrid_path, "ST23", 2023,
        {"year": "YEAR", "state": "PSTATABB", "NOx": "STNOXRTA", "SO2": "STSO2RTA"},
    )
    warnings.warn(NH3_NOTE, stacklevel=2)
    nh3_rates = read_state_rates(
        nh3_path, "2021 NH3 State-level Data", 2021,
        {"year": "YEAR", "state": "PSTATABB", "NH3": "STPM25RTA"},
        {"NH3": "State annual NH3 total output emission rate (lb/MWh)"},
    )
    records = []
    for state in sorted(STATES):
        for pollutant, rate in {**rates_2023[state], **nh3_rates[state]}.items():
            is_nh3 = pollutant == "NH3"
            records.append({
                "state": state,
                "pollutant": pollutant,
                "fabric_pollutant": "SOx" if pollutant == "SO2" else pollutant,
                "source_year": 2021 if is_nh3 else 2023,
                "source_file": nh3_path.name if is_nh3 else egrid_path.name,
                "source_sheet": "2021 NH3 State-level Data" if is_nh3 else "ST23",
                "source_field": {"NOx": "STNOXRTA", "SO2": "STSO2RTA", "NH3": "STPM25RTA"}[pollutant],
                "capacity_mw": CAPACITY_MW,
                "average_load_fraction": AVERAGE_LOAD,
                "hours_per_year": HOURS_PER_YEAR,
                "annual_energy_mwh": ANNUAL_ENERGY_MWH,
                "rate_lb_per_mwh": rate,
                # lb/MWh × 453.59237 g/lb ÷ 1,000 kWh/MWh
                "rate_g_per_kwh": rate * KG_PER_LB,
                "annual_emissions_kg": rate * ANNUAL_ENERGY_MWH * KG_PER_LB,
                "notes": NH3_NOTE if is_nh3 else (
                    "SO2 used as proxy for FABRIC SOx" if pollutant == "SO2" else ""
                ),
            })
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-dir", type=Path,
        default=Path(__file__).resolve().parents[1] / "data",
        help="Directory containing raw/egrid (default: repository data directory)",
    )
    args = parser.parse_args()
    try:
        records = prepare_inputs(args.data_dir)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"Cannot prepare FABRIC inputs: {error}\n")
    output = args.data_dir / "processed" / "fabric_state_inputs.csv"
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=records[0].keys())
        writer.writeheader()
        writer.writerows(records)
    print(f"{len(STATES)} states/DC × 3 pollutants -> {output}")
    print(f"Annual electricity consumption per facility: {ANNUAL_ENERGY_MWH:,.0f} MWh")


if __name__ == "__main__":
    main()
