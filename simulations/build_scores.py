"""Score every CONUS county on all four metrics and save them as one JSON table.

This is step 1 of the weight simulation. Each dataset is loaded once, and the
existing metric functions in scripts/ are reused, so the normalized scores match
the per-county CLIs. Weights are not involved here; run_simulation.py applies
them afterwards.

Usage: python simulations/build_scores.py [--data-dir PATH] [--output PATH]
                                          [--allow-unresolved true|false]
                                          [--cooling-estimates PATH|none]

By default, plants listed in lookups/cooling_water_estimates.csv use estimated
annual cooling water (scripts/estimate_cooling_water.py). This covers El Centro
(389), the only cooling plant of Imperial Irrigation District, whose blank EIA
months otherwise leave 64 CA/AZ/NM/UT counties on CISO, WALC and AZPS unscored.
Pass --cooling-estimates none for reported data only.
Output: simulations/results/county_scores.json (by default)
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import biodiversity as bio  # noqa: E402
import carbon_intensity as carbon  # noqa: E402
from county_combined_score import DEFAULT_WEIGHTS, METRICS, load_weights  # noqa: E402
from county_resolution import ALBERS, CONUS_STATES, DEFAULT_DATA_DIR, load_counties  # noqa: E402
import infrastructure as infra  # noqa: E402
from normalization import suitability  # noqa: E402
import water_stress as water  # noqa: E402

DEFAULT_OUTPUT = Path(__file__).resolve().parent / "results" / "county_scores.json"
STATE_CODES = {fips: code for code, fips in CONUS_STATES.items()}
METRIC_ERRORS = (OSError, ValueError, KeyError, TypeError)


def log(message):
    print(message, file=sys.stderr, flush=True)


def carbon_scores(counties, data_dir):
    """Normalized carbon score per 2023 county, using the CLI's zone assignment."""
    zones = carbon.load_zones(data_dir / "raw/zones/geo.generated.json")
    values = carbon.load_carbon(data_dir / "raw/electricitymaps/carbon_intensity_2023_yearly.json")
    results, errors = {}, {}
    for _, county in counties.iterrows():
        try:
            row = carbon.county_carbon_intensity(county, counties.crs, zones, values)
        except METRIC_ERRORS as error:
            errors[county.GEOID] = str(error)
            continue
        results[county.GEOID] = {"score": row["normalized_score"], "raw": row["carbon_intensity"],
                                 "assignment": row["zone"]}
    return results, errors


def biodiversity_scores(counties, data_dir):
    """Normalized OBI score per 2023 county, with the CLI's stale-audit check."""
    csv_path = data_dir / "processed/fabric_subregion_biodiversity.csv"
    values, metadata = bio.load_biodiversity(csv_path)
    audit = csv_path.parent / "fabric_nh3_plant_audit.csv"
    if metadata.get("preparation", {}).get("plant_audit_sha256") != hashlib.sha256(audit.read_bytes()).hexdigest():
        raise ValueError("NH3 audit changed; rebuild subregion inputs and biodiversity results")
    subregions = bio.load_boundaries(data_dir / "raw/egrid/egrid2023_subregions.zip")
    multiple = bio.load_boundaries(data_dir / "raw/egrid/egrid2023_multiple_subregions.zip", multiple=True)
    results, errors = {}, {}
    for _, county in counties.iterrows():
        try:
            row = bio.county_biodiversity(county, counties.crs, subregions, multiple, values)
        except METRIC_ERRORS as error:
            errors[county.GEOID] = str(error)
            continue
        results[county.GEOID] = {"score": row["normalized_score"], "raw": row["OBI"],
                                 "assignment": row["subregion"]}
    return results, errors


def infrastructure_scores(counties, data_dir):
    """Distance score per 2023 county, min-max normalized over all counties like the CLI."""
    lines = infra.load_transmission(data_dir / "raw/transmission/pages")
    projected = counties.to_crs(ALBERS)
    points = projected.geometry.centroid
    points = points.where(projected.geometry.covers(points), projected.geometry.representative_point())
    (point_idx, line_idx), distances = lines.sindex.nearest(points, return_distance=True, return_all=False)
    cutoff_m = infra.DEFAULT_MAX_DISTANCE_KM * 1000
    raw = {counties.GEOID.iloc[p]: (max(0.0, 1 - float(d) / cutoff_m), float(d) / 1000)
           for p, d in zip(point_idx, distances)}
    minimum = min(score for score, _ in raw.values())
    maximum = max(score for score, _ in raw.values())
    results = {}
    for fips, (score, distance_km) in raw.items():
        normalized = 1.0 if minimum == maximum else (score - minimum) / (maximum - minimum)
        results[fips] = {"score": normalized, "raw": distance_km, "assignment": None}
    return results, {}


def water_scores(counties, data_dir, allow_unresolved, cooling_estimates=None):
    """Water score per 2020 county: grid stress once per zone, normalized over calculable counties."""
    paths = {
        "cooling": data_dir / "raw/eia_cooling_water/Cooling_Boiler_Generator_Data_Summary_2023.xlsx",
        "plants": data_dir / "raw/egrid/egrid2023_data_rev2.xlsx",
        "plant_counties": water.DEFAULT_PLANT_COUNTIES,
    }
    aware = water.load_aware(data_dir / "processed/aware_us_county_filled.csv")
    zones = water.load_zones(data_dir / "raw/zones/geo.generated.json")
    flows = water.load_flows(data_dir / "raw/electricitymaps/power_breakdown_2023_yearly.json")
    errors, zone_counties = {}, {}
    for _, county in counties.iterrows():
        if county.GEOID not in aware.index:
            errors[county.GEOID] = "County missing from AWARE-US"
            continue
        try:
            zone_counties.setdefault(water.site_zone(county, counties.crs, zones), []).append(county.GEOID)
        except ValueError as error:
            errors[county.GEOID] = str(error)
    raw, cache, ignored = {}, {}, set()
    for zone, fips_codes in sorted(zone_counties.items()):
        try:
            local, _, skipped = water.local_water(water.required_zones(zone, flows), flows, aware, paths["plants"], paths["cooling"],
                                                  paths["plant_counties"], counties, zones,
                                                  allow_unresolved, cache,
                                                  cooling_estimates_path=cooling_estimates)
            grid = water.grid_stress(zone, flows, local)["grid_water_stress"]
        except (ValueError, KeyError) as error:
            message = f"{zone}: {error}" if not str(error).startswith(zone) else str(error)
            errors.update(dict.fromkeys(fips_codes, f"grid not calculable: {message}"))
            continue
        ignored.update(skipped)
        for fips in fips_codes:
            raw[fips] = ((float(aware.loc[fips, "annual_cf"]) + grid) / 2, zone)
    if not raw:
        raise ValueError("No counties have calculable water stress")
    minimum = min(value for value, _ in raw.values())
    maximum = max(value for value, _ in raw.values())
    results = {fips: {"score": suitability(value, minimum, maximum), "raw": value, "assignment": zone}
               for fips, (value, zone) in raw.items()}
    return results, errors, sorted(int(code) for code in ignored)


def build(data_dir, allow_unresolved=True, weights_path=DEFAULT_WEIGHTS,
          cooling_estimates=water.DEFAULT_COOLING_ESTIMATES):
    """Return the county score table and its metadata."""
    weights = load_weights(weights_path)
    total_weight = sum(weights.values())
    counties_2023 = load_counties(data_dir / "raw/counties/cb_2023_us_county_500k.zip")
    counties_2020 = load_counties(data_dir / "raw/counties/cb_2020_us_county_500k.zip")

    log("Scoring carbon intensity...")
    carbon_res, carbon_err = carbon_scores(counties_2023, data_dir)
    log("Scoring biodiversity...")
    bio_res, bio_err = biodiversity_scores(counties_2023, data_dir)
    log("Scoring infrastructure...")
    infra_res, infra_err = infrastructure_scores(counties_2023, data_dir)
    log("Scoring water stress (this is the slow step)...")
    water_res, water_err, ignored = water_scores(counties_2020, data_dir, allow_unresolved, cooling_estimates)

    per_metric = {
        "biodiversity": (bio_res, bio_err, set(counties_2023.GEOID), "2023"),
        "carbon_intensity": (carbon_res, carbon_err, set(counties_2023.GEOID), "2023"),
        "water_stress": (water_res, water_err, set(counties_2020.GEOID), "2020"),
        "infrastructure": (infra_res, infra_err, set(counties_2023.GEOID), "2023"),
    }
    names = dict(zip(counties_2020.GEOID, counties_2020.NAMELSAD))
    names.update(zip(counties_2023.GEOID, counties_2023.NAMELSAD))

    table = {}
    for fips in sorted(names):
        entry = {"name": names[fips], "state": STATE_CODES[fips[:2]],
                 "scores": {}, "raw": {}, "assignments": {}, "missing": {}}
        for metric, (results, errors, universe, vintage) in per_metric.items():
            if fips in results:
                entry["scores"][metric] = results[fips]["score"]
                entry["raw"][metric] = results[fips]["raw"]
                if results[fips]["assignment"] is not None:
                    entry["assignments"][metric] = results[fips]["assignment"]
            else:
                entry["scores"][metric] = None
                entry["raw"][metric] = None
                entry["missing"][metric] = (errors.get(fips) if fips in universe
                                            else f"not in {vintage} county boundaries")
        entry["complete"] = all(entry["scores"][m] is not None for m in METRICS)
        entry["baseline_total"] = (sum(entry["scores"][m] * weights[m] for m in METRICS) / total_weight
                                   if entry["complete"] else None)
        if not entry["missing"]:
            del entry["missing"]
        table[fips] = entry

    metadata = {
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "metrics": list(METRICS),
        "baseline_weights": weights,
        "water_allow_unresolved": allow_unresolved,
        "water_ignored_unresolved_plant_codes": ignored,
        "water_estimated_cooling_mgal": ({str(k): v for k, v in water.load_cooling_estimates(cooling_estimates).items()}
                                         if cooling_estimates is not None else {}),
        "raw_units": {"biodiversity": "OBI, species·yr per facility operating year",
                      "carbon_intensity": "gCO2eq/kWh (lifecycle, consumption-based, 2023)",
                      "water_stress": "AWARE-US factor, 50% site + 50% grid",
                      "infrastructure": "km to nearest IN SERVICE line >= 115 kV"},
        "scores": "0-1 suitability, higher is better; same normalization as the per-metric CLIs",
        "counties_total": len(table),
        "counties_complete": sum(entry["complete"] for entry in table.values()),
        "counties_with_metric": {m: sum(table[f]["scores"][m] is not None for f in table) for m in METRICS},
    }
    return {"metadata": metadata, "counties": table}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--allow-unresolved", type=str.lower, choices=["true", "false"], default="true",
                        help="Water: omit unresolved plants instead of failing their grids (default: true)")
    parser.add_argument("--cooling-estimates", default=str(water.DEFAULT_COOLING_ESTIMATES), metavar="PATH",
                        help="Water: estimated cooling consumption for incompletely reported plants "
                             "(default: lookups/cooling_water_estimates.csv; 'none' to disable)")
    args = parser.parse_args(argv)
    estimates = None if args.cooling_estimates.lower() == "none" else Path(args.cooling_estimates)
    try:
        result = build(args.data_dir, args.allow_unresolved == "true", cooling_estimates=estimates)
    except METRIC_ERRORS as error:
        parser.exit(2, f"error: {error}\n")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    meta = result["metadata"]
    log(f"Wrote {args.output}")
    log(f"{meta['counties_complete']} of {meta['counties_total']} counties have all four scores; "
        f"per metric: {meta['counties_with_metric']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
