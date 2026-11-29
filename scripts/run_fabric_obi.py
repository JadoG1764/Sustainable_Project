"""Run bundled FABRIC operational functions with state-specific electricity rates.

Output OBI is the impact of one facility-year, in species·yr.
"""

import argparse
import ast
import csv
import hashlib
import json
import math
import zipfile
from pathlib import Path

from prepare_fabric_inputs import STATES
from normalization import suitability


FUNCTIONS = {"calculate_operational_impacts", "midpoint_to_endpoint"}
CONSTANTS = {"PO4_TO_P_CONVERSION_FACTOR", "TO_CTUe_CONVERSION_FACTOR_FRESHWATER"}


def load_fabric(archive_path):
    """Load original OBI functions without running unrelated hardware regressions.

    The upstream module imports hardware datasets and fits an HDD regression at
    import time. OBI needs only these two unmodified functions and their globals.
    """
    with zipfile.ZipFile(archive_path) as archive:
        modeling = archive.read("FABRIC-master/code/modeling.py")
        loader = archive.read("FABRIC-master/code/load_data.py")
        factors = json.loads(archive.read("FABRIC-master/data/characterization_factors.json"))
    namespace = {"impact_factors": factors["impact_factors"]["manufacturing"]}
    nodes = []
    for source in (modeling, loader):
        for node in ast.parse(source).body:
            if isinstance(node, ast.FunctionDef) and node.name in FUNCTIONS:
                nodes.append(node)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id in CONSTANTS:
                        namespace[target.id] = ast.literal_eval(node.value)
    if {node.name for node in nodes} != FUNCTIONS or not CONSTANTS <= namespace.keys():
        raise ValueError("The bundled FABRIC functions/constants have changed")
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(archive_path), "exec"), namespace)
    return namespace, hashlib.sha256(archive_path.read_bytes()).hexdigest()


def read_inputs(path):
    states = {}
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            state, pollutant = row["state"], row["fabric_pollutant"]
            if state not in STATES or pollutant not in {"SOx", "NOx", "NH3"}:
                raise ValueError(f"Unexpected state/pollutant: {state}/{pollutant}")
            values = {key: float(row[key]) for key in (
                "capacity_mw", "average_load_fraction", "hours_per_year",
                "annual_energy_mwh", "rate_g_per_kwh", "annual_emissions_kg",
            )}
            if any(not math.isfinite(value) or value < 0 for value in values.values()):
                raise ValueError(f"Invalid numeric input for {state}/{pollutant}")
            if values["capacity_mw"] <= 0 or not 0 < values["average_load_fraction"] <= 1:
                raise ValueError(f"Invalid facility power/load for {state}")
            if values["hours_per_year"] != 8760:
                raise ValueError("FABRIC's operational function assumes 8760 hours/year")
            energy = values["capacity_mw"] * values["average_load_fraction"] * 8760
            if not math.isclose(energy, values["annual_energy_mwh"], rel_tol=1e-12):
                raise ValueError(f"Inconsistent energy input for {state}/{pollutant}")
            mass = values["rate_g_per_kwh"] * energy  # g/kWh × MWh = kg
            if not math.isclose(mass, values["annual_emissions_kg"], rel_tol=1e-12):
                raise ValueError(f"Inconsistent rate/mass input for {state}/{pollutant}")
            pollutants = states.setdefault(state, {})
            if pollutant in pollutants:
                raise ValueError(f"Duplicate pollutant for {state}: {pollutant}")
            pollutants[pollutant] = values
    if states.keys() != STATES:
        raise ValueError("Input must contain all 50 states and DC")
    for state, pollutants in states.items():
        if pollutants.keys() != {"SOx", "NOx", "NH3"}:
            raise ValueError(f"Incomplete pollutant inputs for {state}")
        for key in ("capacity_mw", "average_load_fraction", "annual_energy_mwh"):
            if len({values[key] for values in pollutants.values()}) != 1:
                raise ValueError(f"Inconsistent facility assumptions for {state}")
    return states


def calculate_obi(fabric, pollutants):
    # The upstream function selects hard-coded US factors using a year index.
    # Supply this state's constant factors in every slot, avoiding the upstream
    # year-offset ambiguity and retaining its original operational calculation.
    fabric["unified_emission_factors"] = {
        pollutant: {"US": [values["rate_g_per_kwh"]] * 5}
        for pollutant, values in pollutants.items()
    }
    facility = pollutants["SOx"]
    # CPU is only the upstream function's linear watts × load electricity path;
    # this aggregate power carrier does not assert an actual CPU inventory.
    power_carrier = {
        "component_type": "CPU", "production_year": 2023,
        "TDP": facility["capacity_mw"] * 1_000_000,
    }
    midpoint = fabric["calculate_operational_impacts"](
        power_carrier, facility["average_load_fraction"], years=1,
    )
    endpoint = fabric["midpoint_to_endpoint"](midpoint)
    return sum(endpoint.values())


def main():
    data_dir = Path(__file__).resolve().parents[1] / "data"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=data_dir / "processed/fabric_state_inputs.csv")
    parser.add_argument("--fabric-archive", type=Path, default=data_dir / "raw/fabric/FABRIC-master.zip")
    parser.add_argument("--output", type=Path, default=data_dir / "processed/fabric_state_biodiversity.csv")
    args = parser.parse_args()
    fabric, archive_hash = load_fabric(args.fabric_archive)
    states = read_inputs(args.input)
    records = [
        {"US State": state, "OBI": calculate_obi(fabric, pollutants)}
        for state, pollutants in sorted(states.items())
    ]
    minimum = min(record["OBI"] for record in records)
    maximum = max(record["OBI"] for record in records)
    for record in records:
        record["normalized_score"] = suitability(record["OBI"], minimum, maximum)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["US State", "OBI", "normalized_score"])
        writer.writeheader()
        writer.writerows(records)
    metadata = {
        "model": "Bundled FABRIC calculate_operational_impacts + midpoint_to_endpoint (unmodified functions)",
        "fabric_archive_sha256": archive_hash,
        "input_file": str(args.input),
        "input_sha256": hashlib.sha256(args.input.read_bytes()).hexdigest(),
        "period": "One non-leap operating year (8760 h)",
        "OBI_units": "species·yr per facility operating year; absolute impact, not normalized",
        "normalization": {"minimum": minimum, "maximum": maximum,
                          "scope": "50 states and DC", "direction": "higher is better"},
        "geography": "50 states and DC; state abbreviations in US State column",
        "source_caveats": [
            "NOx/SO2 rates are 2023; NH3 uses the draft 2021 state proxy with inconsistent PM2.5 field codes",
            "eGRID SO2 is used as the FABRIC SOx proxy",
            "State generation mix; interstate electricity trade is not modeled",
            "Operational freshwater ecotoxicity is zero under the bundled FABRIC assumption",
        ],
    }
    args.output.with_suffix(".metadata.json").write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8",
    )
    print(f"Wrote {len(records)} state/DC results to {args.output}")
    print("OBI: species·yr for one operating year.")


if __name__ == "__main__":
    main()
