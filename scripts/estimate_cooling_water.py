"""Estimate annual cooling-water consumption for plants whose EIA reports are incomplete.

For each target plant, the estimate is its eGRID 2023 annual net generation times
the median water-consumption intensity (gallons/MWh) of peer plants: plants with
the same eGRID fuel category within --radius-km whose cooling systems are all
closed-loop and whose 2023 EIA consumption is complete. With fewer than
--min-peers peers, the intensity falls back to the --fallback-percentile
(default 80th, deliberately high) of all such peers nationwide.

Output: lookups/cooling_water_estimates.csv, read by water_stress.local_water via
its cooling_estimates_path argument. The estimates are a modeling assumption,
not reported data.

Usage: python scripts/estimate_cooling_water.py [PLANT ...] [--data-dir PATH] [--output PATH]
"""

import argparse
from pathlib import Path
import sys

import numpy as np
import pandas as pd

import water_stress as water
from county_resolution import DEFAULT_DATA_DIR

DEFAULT_OUTPUT = Path(__file__).resolve().parents[1] / "lookups/cooling_water_estimates.csv"
DEFAULT_TARGETS = (389,)  # El Centro (Imperial Irrigation District): blank months in 2023
EARTH_RADIUS_KM = 6371.0


def distance_km(lat, lon, lat0, lon0):
    lat, lon, lat0, lon0 = map(np.radians, (lat, lon, lat0, lon0))
    a = np.sin((lat - lat0) / 2) ** 2 + np.cos(lat) * np.cos(lat0) * np.sin((lon - lon0) / 2) ** 2
    return 2 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(a))


def peer_table(cooling_path, plant_path):
    """Plants with complete 2023 consumption, all-closed cooling and positive eGRID generation."""
    records = water.read_cooling_excel(cooling_path, usecols=["Plant Code", "Cooling System Type"])
    closed = records.groupby("Plant Code")["Cooling System Type"].agg(lambda s: set(s.dropna()) == {"Closed"})
    raw = water.cooling_records(cooling_path)
    totals = water.load_cooling(cooling_path, set(raw["Plant Code"]), allow_unresolved=True)
    plants = pd.read_excel(plant_path, sheet_name="PLNT23", header=1,
                           usecols=["ORISPL", "PNAME", "PSTATABB", "LAT", "LON", "PLFUELCT", "PLNGENAN"])
    plants = plants.set_index("ORISPL")
    peers = plants[plants.index.isin(totals) & plants.index.isin(closed[closed].index)
                   & (plants.PLNGENAN > 0)].copy()
    peers["water_mgal"] = peers.index.map(totals)
    peers["gal_per_mwh"] = peers.water_mgal * 1e6 / peers.PLNGENAN
    return plants, peers


def estimate(code, plants, peers, radius_km, min_peers, fallback_percentile):
    if code not in plants.index:
        raise ValueError(f"Plant {code} is not in eGRID; generation unknown")
    target = plants.loc[code]
    if not target.PLNGENAN > 0:
        raise ValueError(f"Plant {code} has no positive eGRID net generation")
    same_fuel = peers[(peers.PLFUELCT == target.PLFUELCT) & (peers.index != code)]
    near = same_fuel[distance_km(same_fuel.LAT, same_fuel.LON, target.LAT, target.LON) <= radius_km]
    if len(near) >= min_peers:
        intensity, used = float(near.gal_per_mwh.median()), near
        method = f"median of {len(near)} {target.PLFUELCT} closed-cooling plants within {radius_km:g} km"
    else:
        intensity, used = float(same_fuel.gal_per_mwh.quantile(fallback_percentile / 100)), same_fuel
        method = (f"{fallback_percentile:g}th percentile of {len(same_fuel)} {target.PLFUELCT} closed-cooling "
                  f"plants nationwide (only {len(near)} within {radius_km:g} km)")
    return {"plant_code": code, "plant_name": target.PNAME, "state": target.PSTATABB,
            "annual_mgal": round(intensity * target.PLNGENAN / 1e6, 3),
            "gal_per_mwh": round(intensity, 2), "net_generation_mwh": float(target.PLNGENAN),
            "method": method, "peer_plants": " ".join(str(c) for c in sorted(used.index)),
            "source": "EIA 2023 Cooling Summary consumption; eGRID2023 PLNT23 PLNGENAN, LAT/LON, PLFUELCT"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("plants", nargs="*", type=int, default=list(DEFAULT_TARGETS))
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--radius-km", type=float, default=400.0)
    parser.add_argument("--min-peers", type=int, default=3)
    parser.add_argument("--fallback-percentile", type=float, default=80.0)
    args = parser.parse_args(argv)
    plants, peers = peer_table(
        args.data_dir / "raw/eia_cooling_water/Cooling_Boiler_Generator_Data_Summary_2023.xlsx",
        args.data_dir / "raw/egrid/egrid2023_data_rev2.xlsx")
    try:
        rows = [estimate(code, plants, peers, args.radius_km, args.min_peers, args.fallback_percentile)
                for code in args.plants]
    except ValueError as error:
        parser.exit(2, f"error: {error}\n")
    pd.DataFrame(rows).to_csv(args.output, index=False, lineterminator="\n")
    for row in rows:
        print(f"{row['plant_code']} {row['plant_name']}: {row['annual_mgal']:.1f} MG "
              f"({row['gal_per_mwh']:.0f} gal/MWh; {row['method']})", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
