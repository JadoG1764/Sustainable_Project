"""Look up a CONUS county's 2023 Electricity Maps carbon intensity.

The county inherits the value of the zone at its projected centroid (an interior
point if the centroid falls outside the county). This is a spatial proxy, not a
measurement of the county's electricity mix. See README.md for limitations.
"""

import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import sys

import geopandas as gpd

from normalization import suitability


DEFAULT_DATA_DIR = Path(__file__).resolve().parents[1] / "data"
YEAR = 2023
ALBERS = 5070
# Includes DC and county equivalents; excludes Alaska, Hawaii and territories.
CONUS_STATES = dict(item.split(":") for item in (
    "AL:01 AZ:04 AR:05 CA:06 CO:08 CT:09 DE:10 DC:11 FL:12 GA:13 "
    "ID:16 IL:17 IN:18 IA:19 KS:20 KY:21 LA:22 ME:23 MD:24 MA:25 "
    "MI:26 MN:27 MS:28 MO:29 MT:30 NE:31 NV:32 NH:33 NJ:34 NM:35 "
    "NY:36 NC:37 ND:38 OH:39 OK:40 OR:41 PA:42 RI:44 SC:45 SD:46 "
    "TN:47 TX:48 UT:49 VT:50 VA:51 WA:53 WV:54 WI:55 WY:56"
).split())


def read_json(path):
    with Path(path).open(encoding="utf-8") as handle:
        return json.load(handle)


def load_carbon(path):
    """Validate annual, consumption-based lifecycle values without recomputing CI."""
    result = {}
    for zone, payload in read_json(path).items():
        if not isinstance(payload, dict) or any(
            payload.get(key) != "yearly"
            for key in ("temporalGranularity", "aggregationPeriod")
        ):
            raise ValueError(f"{zone}: expected yearly carbon intensity data")
        rows = payload.get("data")
        if not isinstance(rows, list):
            raise ValueError(f"{zone}: expected a data array")
        matches = []
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError(f"{zone}: invalid carbon intensity record")
            try:
                timestamp = datetime.fromisoformat(row["datetime"].replace("Z", "+00:00"))
            except (KeyError, TypeError, AttributeError, ValueError) as exc:
                raise ValueError(f"{zone}: invalid record datetime") from exc
            if timestamp.year == YEAR:
                matches.append(row)
        if len(matches) != 1:
            raise ValueError(f"{zone}: expected exactly one {YEAR} annual record")
        row = matches[0]
        if payload.get("zone") != zone or row.get("zone") != zone:
            raise ValueError(f"{zone}: inconsistent zone identifiers")
        value = row.get("carbonIntensity")
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value < 0):
            raise ValueError(f"{zone}: carbonIntensity must be finite and nonnegative")
        if row.get("flowTraced") is not True or row.get("emissionFactorType") != "lifecycle":
            raise ValueError(f"{zone}: expected flow-traced lifecycle carbon intensity")
        if not isinstance(row.get("isEstimated"), bool):
            raise ValueError(f"{zone}: expected an isEstimated flag")
        result[zone] = row
    return result


def load_counties(path):
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"County boundary file not found: {path}")
    source = f"zip://{path}" if path.suffix.lower() == ".zip" else str(path)
    counties = gpd.read_file(source)
    required = {"STATEFP", "GEOID", "NAME", "NAMELSAD", "geometry"}
    if not required.issubset(counties.columns) or counties.crs is None:
        raise ValueError("County boundaries need a CRS and Census STATEFP/GEOID/NAME/NAMELSAD fields")
    return counties[counties["STATEFP"].isin(CONUS_STATES.values())].copy()


def select_county(counties, county, state=None):
    """Accept a five-digit FIPS code or an exact Census name plus state code."""
    county = " ".join(county.split())
    if state is not None:
        state = state.strip().upper()
        if state not in CONUS_STATES:
            raise ValueError("State must be a CONUS two-letter abbreviation (including DC)")
    if county.isdecimal():
        if len(county) != 5 or county[:2] not in CONUS_STATES.values():
            raise ValueError("Use a five-digit CONUS county FIPS code, preserving leading zeros")
        matches = counties[counties["GEOID"] == county]
    else:
        if state is None:
            raise ValueError("County names require --state, for example 'Salt Lake' --state UT")
        name = county.casefold()
        matches = counties[
            (counties["STATEFP"] == CONUS_STATES[state])
            & ((counties["NAME"].str.casefold() == name)
               | (counties["NAMELSAD"].str.casefold() == name))
        ]
    if state is not None:
        matches = matches[matches["STATEFP"] == CONUS_STATES[state]]
    if matches.empty:
        raise ValueError(f"CONUS county {county!r} not found; check its FIPS, state and boundary vintage")
    if len(matches) != 1:
        raise ValueError(f"County {county!r} is ambiguous; use its five-digit FIPS or full Census label")
    return matches.iloc[0]


def load_zones(path):
    """Use service-area features only; convex hulls would invent coverage."""
    features = []
    for zone, zone_features in read_json(path)["zoneToGeometryFeatures"].items():
        if zone.startswith("US-") and not zone.startswith(("US-AK", "US-HI")):
            for feature in zone_features:
                features.append({
                    "type": "Feature", "geometry": feature["geometry"],
                    "properties": {"zone": zone},
                })
    if not features:
        raise ValueError("No CONUS zone boundary features found")
    zones = gpd.GeoDataFrame.from_features(features, crs=4326)
    if zones.geometry.is_empty.any() or not zones.geometry.is_valid.all():
        raise ValueError("Zone boundaries contain empty or invalid geometries")
    zones = zones.dissolve(by="zone").to_crs(ALBERS)
    zones["area_m2"] = zones.geometry.area
    return zones


def county_carbon_intensity(county, county_crs, zones, carbon, max_distance_km=50.0):
    """Return a value with mapping provenance; zones must use EPSG:5070."""
    if not math.isfinite(max_distance_km) or max_distance_km < 0:
        raise ValueError("Maximum distance must be finite and nonnegative")
    if zones.crs is None or zones.crs.to_epsg() != ALBERS or zones.empty:
        raise ValueError("Zone boundaries must be nonempty and projected to EPSG:5070")
    geometry = gpd.GeoSeries([county.geometry], crs=county_crs).to_crs(ALBERS).iloc[0]
    if geometry is None or geometry.is_empty or not geometry.is_valid:
        raise ValueError(f"{county['GEOID']}: empty or invalid county geometry")
    point = geometry.centroid
    point_method = "centroid"
    if not geometry.covers(point):
        point = geometry.representative_point()
        point_method = "interior_point"

    candidates = zones[zones.geometry.covers(point)]
    distance_km = 0.0
    method = "point_in_zone"
    if candidates.empty:
        distances = zones.geometry.distance(point)
        distance_km = float(distances.min()) / 1000
        if distance_km > max_distance_km:
            raise ValueError(
                f"{county['GEOID']}: nearest zone is {distance_km:.2f} km away, "
                f"exceeding the {max_distance_km:g} km limit"
            )
        candidates = zones[(distances - distances.min()).abs() <= 1e-6]
        method = "nearest_zone"
    # Favor a smaller service area for nested zones, then zone code for ties.
    zone = candidates.assign(zone_code=candidates.index).sort_values(
        ["area_m2", "zone_code"]
    ).index[0]
    if zone not in carbon:
        raise ValueError(f"{zone}: no {YEAR} carbon intensity; refusing to substitute another zone")
    row = carbon[zone]
    values = [item["carbonIntensity"] for item in carbon.values()]
    minimum, maximum = min(values), max(values)
    lonlat = gpd.GeoSeries([point], crs=ALBERS).to_crs(4326).iloc[0]
    state = next(code for code, fips in CONUS_STATES.items() if fips == county["STATEFP"])
    return {
        "county_fips": county["GEOID"], "county_name": county["NAMELSAD"],
        "state": state, "year": YEAR, "zone": zone,
        "carbon_intensity": row["carbonIntensity"], "unit": "gCO2eq/kWh",
        "normalized_score": suitability(row["carbonIntensity"], minimum, maximum),
        "normalization": {"minimum": minimum, "maximum": maximum, "scope": "all loaded zones"},
        "emission_factor_type": row["emissionFactorType"], "flow_traced": row["flowTraced"],
        "is_estimated": row["isEstimated"], "estimation_method": row.get("estimationMethod"),
        "mapping_method": method, "point_method": point_method,
        "lookup_point": {"latitude": lonlat.y, "longitude": lonlat.x},
        "distance_to_zone_km": distance_km, "candidate_zones": sorted(candidates.index),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("county", help="Five-digit county FIPS, or county name with --state")
    parser.add_argument("--state", help="Two-letter CONUS state abbreviation, e.g. UT")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--counties", type=Path, help="County boundaries; defaults to Census 2023 ZIP")
    parser.add_argument("--json", action="store_true", help="Include units, zone and mapping provenance")
    parser.add_argument("--max-distance-km", type=float, default=50.0,
                        help="Maximum nearest-zone fallback distance (default: 50; 0 disables it)")
    parser.add_argument("--allow-unresolved", type=str.lower, choices=["true", "false"],
                        default="false", help="Compatibility option; this metric has no unresolved-plant handling")
    args = parser.parse_args(argv)
    county_path = args.counties or args.data_dir / "raw/counties/cb_2023_us_county_500k.zip"
    carbon_path = args.data_dir / "raw/electricitymaps/carbon_intensity_2023_yearly.json"
    zone_path = args.data_dir / "raw/zones/geo.generated.json"
    try:
        counties = load_counties(county_path)
        county = select_county(counties, args.county, args.state)
        result = county_carbon_intensity(
            county, counties.crs, load_zones(zone_path), load_carbon(carbon_path),
            args.max_distance_km,
        )
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(2, f"error: {exc}\n")
    result["sources"] = {
        "carbon_intensity": str(carbon_path.resolve()),
        "zone_boundaries": str(zone_path.resolve()), "county_boundaries": str(county_path.resolve()),
    }
    if result["mapping_method"] == "nearest_zone":
        print(f"warning: county lookup point is outside zone boundaries; using nearest zone "
              f"{result['zone']} ({result['distance_to_zone_km']:.2f} km away). "
              "This spatial fallback may not identify the supplying grid.", file=sys.stderr)
    if len(result["candidate_zones"]) > 1:
        print(f"warning: multiple candidate zones; selected {result['zone']} by "
              "smallest area, then zone code. Use --json to inspect candidates.", file=sys.stderr)
    if args.json:
        print(json.dumps(result, indent=2, allow_nan=False))
    else:
        print(f"{result['normalized_score']:g}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
