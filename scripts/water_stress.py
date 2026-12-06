"""Look up CONUS county water stress: 50% site AWARE-US + 50% grid AWARE-US.

Grid factors are weighted by reported cooling-water consumption, with one-hop
electricity imports and proportional allocation of exports. Unresolved plants
fail by default; --allow-unresolved true explicitly excludes them.
"""

import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import re
import sys
import warnings

import pandas as pd

from normalization import suitability
from carbon_intensity import load_zones
from county_resolution import ALBERS, CONUS_STATES, DEFAULT_DATA_DIR, county_point, load_counties, select_county

WATER_COLUMN = "Water Consumption Volume (Million Gallons)"
DEFAULT_PLANT_COUNTIES = Path(__file__).resolve().parents[1] / "lookups/ferc_plant_counties.csv"
DEFAULT_COUNTY_CORRECTIONS = Path(__file__).resolve().parents[1] / "lookups/egrid_county_corrections.csv"
DEFAULT_ZONE_OVERRIDES = Path(__file__).resolve().parents[1] / "lookups/plant_zone_overrides.csv"
DEFAULT_COOLING_ESTIMATES = Path(__file__).resolve().parents[1] / "lookups/cooling_water_estimates.csv"
# Electricity Maps sources that may use cooling water; "unknown" is treated as possibly thermal.
POSSIBLY_THERMAL = ("coal", "gas", "oil", "nuclear", "biomass", "geothermal", "unknown")
# Electricity Maps zones outside the US use other ISO country prefixes (CA-QC, MX-BC).
INTERNATIONAL_ZONE = re.compile(r"^(?!US-)[A-Z]{2}(-|$)")


def is_international(zone):
    """True for a non-US zone: AWARE-US, eGRID and EIA cooling data do not cover it."""
    return bool(INTERNATIONAL_ZONE.match(zone))


def required_zones(zone, flows):
    """The local zone plus its direct US imports; international imports are excluded."""
    return {zone} | {source for source, value in flows[zone]["imports"].items()
                     if value > 0 and not is_international(source)}


def nonnegative(value):
    """Validate a finite, nonnegative numeric input without coercing text or booleans."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError(f"Expected a finite nonnegative number, got {value!r}")
    return value


def load_aware(path):
    """Validate annual county factors and retain the supplied gap-fill provenance."""
    frame = pd.read_csv(path, dtype={"fips": str}, keep_default_na=False)
    required = {"fips", "NAME", "STUSPS", "annual_cf", "fill_method"}
    if not required <= set(frame.columns) or frame.empty:
        raise ValueError("AWARE-US file lacks required county fields")
    if (not frame.fips.str.fullmatch(r"\d{5}").all() or frame.fips.duplicated().any()
            or not (frame.STUSPS.map(CONUS_STATES) == frame.fips.str[:2]).all()):
        raise ValueError("AWARE-US requires unique five-digit CONUS county FIPS and matching states")
    frame["annual_cf"] = pd.to_numeric(frame.annual_cf, errors="raise")
    for value in frame.annual_cf:
        nonnegative(value)
    if (frame.NAME.str.strip().eq("").any()
            or not frame.fill_method.isin(["aware_us", "neighbor_mean", "nearest_3_mean"]).all()):
        raise ValueError("AWARE-US county names or fill methods are missing/invalid")
    return frame.set_index("fips")


def site_zone(county, crs, zones):
    """Require the projected county centroid to lie inside exactly one grid zone."""
    point, _ = county_point(county, crs, allow_interior=False)
    if zones.crs is None or zones.crs.to_epsg() != ALBERS:
        raise ValueError('Zone boundaries must be projected to EPSG:5070')
    matches = zones[zones.geometry.covers(point)]
    if len(matches) != 1:
        raise ValueError("County centroid must intersect exactly one grid zone; no nearest-zone substitution")
    return matches.index[0]


def read_cooling_excel(path, **kwargs):
    """Read EIA cells; unsupported print headers/footers do not affect them."""
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore", message=r"^Cannot parse header or footer so it will be ignored$",
            category=UserWarning, module=r"^openpyxl\.worksheet\.header_footer$",
        )
        return pd.read_excel(path, sheet_name="Summary", header=2, **kwargs)


def cooling_records(path, cache=None):
    """Read the required Summary columns once when a lookup supplies a cache."""
    if cache is not None and "cooling" in cache:
        return cache["cooling"].copy()
    frame = read_cooling_excel(path, usecols=["Plant Code", "Cooling ID", "Year", "Month", WATER_COLUMN])
    if cache is not None:
        cache["cooling"] = frame.copy()
    return frame


def load_cooling_estimates(path):
    """Validate estimated annual consumption {plant: million gallons} for incompletely reported plants."""
    frame = pd.read_csv(path, keep_default_na=False)
    if not {"plant_code", "annual_mgal", "method", "source"} <= set(frame.columns):
        raise ValueError("Cooling-water estimates lack required fields")
    if frame.plant_code.duplicated().any() or frame[["method", "source"]].apply(
            lambda column: column.astype(str).str.strip().eq("")).any().any():
        raise ValueError("Cooling-water estimates need unique plants, a method and a source")
    return {int(row.plant_code): nonnegative(float(row.annual_mgal)) for row in frame.itertuples()}


def load_cooling(path, plant_ids, allow_unresolved=False, cache=None, estimates=None):
    """Sum complete 2023 cooling-system months into annual plant consumption.

    Reject missing plants, blank consumption, or incomplete systems by default;
    permissive mode excludes the whole affected plant. Nonnumeric or infinite
    values and duplicate system/month records always fail. Negative months are
    accepted as reported corrections: the year is summed as reported, and only
    a negative annual plant total is rejected. Plants in estimates (an explicit
    modeling assumption) use the estimated annual total instead of EIA records.
    """
    estimates = {code: value for code, value in (estimates or {}).items() if code in plant_ids}
    plant_ids = set(plant_ids) - set(estimates)
    frame = cooling_records(path, cache)
    frame = frame[frame["Plant Code"].isin(plant_ids)].copy()
    if set(frame["Plant Code"]) != set(plant_ids) and not allow_unresolved:
        raise ValueError("Required plants have no EIA cooling-water records")
    missing = frame[WATER_COLUMN].isna() | frame[WATER_COLUMN].astype(str).str.strip().eq("")
    if missing.any():
        if not allow_unresolved:
            raise ValueError("Missing EIA cooling-water consumption for required plants")
        # Omit the entire plant, not just blank months or individual systems.
        frame = frame[~frame["Plant Code"].isin(frame.loc[missing, "Plant Code"])].copy()
    try:
        frame[WATER_COLUMN] = pd.to_numeric(frame[WATER_COLUMN], errors="raise")
    except ValueError as error:
        raise ValueError("Missing or nonnumeric EIA cooling-water consumption for required plants") from error
    for value in frame[WATER_COLUMN]:
        if not math.isfinite(value):
            raise ValueError(f"Expected finite EIA cooling-water consumption, got {value!r}")
    if not (pd.to_numeric(frame.Year, errors="raise") == 2023).all():
        raise ValueError("EIA cooling records must be for 2023")
    frame["Month"] = pd.to_numeric(frame.Month, errors="raise")
    if frame["Cooling ID"].isna().any() or frame["Cooling ID"].astype(str).str.strip().eq("").any():
        raise ValueError("Missing EIA cooling-system ID")
    frame["Cooling ID"] = frame["Cooling ID"].astype(str).str.strip()
    # A shared cooling system is repeated once per boiler with the same volume;
    # count it once. Conflicting values for one system/month still fail.
    frame = frame.drop_duplicates(["Plant Code", "Cooling ID", "Month", WATER_COLUMN])
    if frame.duplicated(["Plant Code", "Cooling ID", "Month"]).any():
        raise ValueError("Conflicting duplicate EIA plant/cooling-system/month records")
    incomplete = set()
    for (plant, _), group in frame.groupby(["Plant Code", "Cooling ID"]):
        if set(group.Month) != set(range(1, 13)):
            if not allow_unresolved:
                raise ValueError("Each EIA cooling system requires all 12 months; no annualization")
            incomplete.add(plant)
    frame = frame[~frame["Plant Code"].isin(incomplete)]
    totals = frame.groupby("Plant Code")[WATER_COLUMN].sum().to_dict()
    negative = sorted(code for code, total in totals.items() if total < 0)
    if negative:
        raise ValueError(f"Negative annual EIA cooling-water consumption for plants {negative}")
    return {**totals, **estimates}


def load_flows(path):
    """Validate one 2023 annual production/import/export record per source zone."""
    with Path(path).open(encoding="utf-8") as handle:
        payloads = json.load(handle)
    flows = {}
    for zone, payload in payloads.items():
        if (payload.get("zone") != zone or payload.get("temporalGranularity") != "yearly"
                or payload.get("aggregationPeriod") != "yearly"):
            raise ValueError(f"{zone}: expected annual zone power data")
        rows = [row for row in payload["data"]
                if datetime.fromisoformat(row["datetime"].replace("Z", "+00:00")).year == 2023]
        if len(rows) != 1 or rows[0]["zone"] != zone:
            raise ValueError(f"{zone}: expected one matching 2023 power record")
        row = rows[0]
        breakdown = row.get("powerProductionBreakdown")
        # Generation that may need cooling water; None when the mix is unreported.
        thermal = (sum(nonnegative(breakdown.get(source) or 0) for source in POSSIBLY_THERMAL)
                   if isinstance(breakdown, dict) else None)
        flows[zone] = {"production": nonnegative(row["powerProductionTotal"]),
                       "imports": row["powerImportBreakdown"],
                       "exports": nonnegative(row["powerExportTotal"]),
                       "possibly_thermal": thermal}
        for value in flows[zone]["imports"].values():
            nonnegative(value)
    return flows


def grid_stress(zone, flows, local):
    """Weight source factors by water embedded in retained local/imported energy.

    Exports remove the same fraction from every source's water. Imported water
    uses the exporter's local generation intensity, without tracing another hop.
    International imports have no US water data and are excluded; their share of
    supply is reported. A source zone with no cooling plants contributes zero water.
    """
    if zone not in flows:
        raise ValueError(f"{zone}: missing annual electricity data")
    flow = flows[zone]
    production = nonnegative(flow["production"])
    imports = {source: nonnegative(value) for source, value in flow["imports"].items()}
    supply = production + sum(imports.values())
    exports = nonnegative(flow["exports"])
    if supply <= 0 or exports >= supply or zone in imports:
        raise ValueError(f"{zone}: invalid supply/exports or self-imports")
    excluded = {source: value for source, value in imports.items() if value > 0 and is_international(source)}
    energy = {zone: production, **{source: value for source, value in imports.items()
                                   if value > 0 and source not in excluded}}
    water = weighted = 0.0
    for source, supplied in energy.items():
        if supplied == 0:
            continue
        if source not in flows or source not in local:
            raise ValueError(f"{source}: missing source-zone water or electricity data")
        generated = nonnegative(flows[source]["production"])
        if generated <= 0:
            raise ValueError(f"{source}: cannot estimate water intensity with zero generation")
        water += nonnegative(local[source]["water"]) * supplied / generated
        weighted += nonnegative(local[source]["weighted_water"]) * supplied / generated
    retained = water * (supply - exports) / supply
    if retained <= 0:
        raise ValueError(f"{zone}: no positive water-consumption weights; grid stress undefined")
    sources = sorted(source for source, value in energy.items() if value > 0)
    return {"grid_water_stress": weighted / water, "retained_water_mgal": retained,
            "source_zones": sources,
            "zero_cooling_source_zones": [source for source in sources
                                          if local[source].get("cooling_plants") == 0],
            "excluded_international_imports": sorted(excluded),
            "excluded_international_import_share": sum(excluded.values()) / supply}


def load_plant_counties(path):
    """Validate unique plant/2020-county mappings, retaining optional sourced BA fields."""
    frame = pd.read_csv(path, dtype={"county_fips": str}, keep_default_na=False)
    if not {"plant_code", "state", "county", "county_fips"} <= set(frame.columns):
        raise ValueError("Plant county mapping lacks required fields")
    if (frame.plant_code.duplicated().any()
            or not frame.county_fips.str.fullmatch(r"\d{5}").all()
            or not (frame.state.map(CONUS_STATES) == frame.county_fips.str[:2]).all()):
        raise ValueError("Plant county mapping requires unique codes and valid CONUS county FIPS")
    return frame.set_index("plant_code")


def load_county_corrections(path):
    """Validate sourced 2020 county FIPS for eGRID plants whose county code is blank."""
    frame = pd.read_csv(path, dtype={"county_fips": str}, keep_default_na=False)
    if not {"plant_code", "state", "county_fips", "source"} <= set(frame.columns):
        raise ValueError("eGRID county corrections lack required fields")
    if (frame.plant_code.duplicated().any()
            or not frame.county_fips.str.fullmatch(r"\d{5}").all()
            or not (frame.state.map(CONUS_STATES) == frame.county_fips.str[:2]).all()
            or frame.source.str.strip().eq("").any()):
        raise ValueError("eGRID county corrections need unique plants, a source, and valid CONUS county FIPS")
    return dict(zip(frame.plant_code, frame.county_fips))


def apply_county_corrections(plants, corrections):
    """Fill blank eGRID county codes; refuse corrections that conflict with eGRID.

    Corrections for plants absent from the supplied eGRID file do not apply.
    """
    plants = plants.copy()
    for code, fips in corrections.items():
        rows = plants.ORISPL == code
        if not rows.any():
            continue
        state = plants.loc[rows, "FIPSST"].astype(str).str.zfill(2)
        current = plants.loc[rows, "FIPSCNTY"]
        blank = current.isna() | current.astype(str).str.strip().str.lstrip("0").eq("")
        if not (state == fips[:2]).all() or not (blank | (current.astype(str).str.zfill(3) == fips[2:])).all():
            raise ValueError(f"eGRID county correction for plant {code} conflicts with eGRID; review it")
        plants.loc[rows, "FIPSCNTY"] = fips[2:]
    return plants


def load_zone_overrides(path):
    """Validate sourced plant balancing-authority overrides: {plant: (eGRID BA, assigned BA)}."""
    frame = pd.read_csv(path, keep_default_na=False)
    if not {"plant_code", "egrid_ba", "ba", "source"} <= set(frame.columns):
        raise ValueError("Plant zone overrides lack required fields")
    if (frame.plant_code.duplicated().any()
            or frame[["egrid_ba", "ba", "source"]].apply(lambda column: column.str.strip().eq("")).any().any()):
        raise ValueError("Plant zone overrides need unique plants and nonblank eGRID BA, BA and source")
    return {row.plant_code: (row.egrid_ba.strip(), row.ba.strip()) for row in frame.itertuples()}


def apply_zone_overrides(plants, overrides):
    """Reassign eGRID balancing authorities; refuse overrides whose eGRID BA has changed.

    Overrides for plants absent from the supplied eGRID file do not apply.
    """
    plants = plants.copy()
    for code, (egrid_ba, ba) in overrides.items():
        rows = plants.ORISPL == code
        if not rows.any():
            continue
        if not (plants.loc[rows, "BACODE"] == egrid_ba).all():
            raise ValueError(f"Plant zone override for plant {code} expects eGRID BA {egrid_ba}; review it")
        plants.loc[rows, "BACODE"] = ba
    return plants


def check_unresolved_plants(plant_counties, needed, counties, zones, allow_unresolved=False):
    """Block only unresolved plants whose county could overlap a required grid.

    A county does not establish a plant's balancing authority. All intersecting
    zones are considered, rather than guessing the plant location at a centroid.
    """
    if allow_unresolved:
        return sorted(plant_counties)
    related = []
    for code, fips in sorted(plant_counties.items()):
        county = counties[counties.GEOID == fips]
        if len(county) != 1:
            raise ValueError(f"Plant {code}: county {fips!r} missing or ambiguous; relevance unknown")
        geometry = county.to_crs(zones.crs).geometry.iloc[0]
        if geometry is None or geometry.is_empty or not geometry.is_valid:
            raise ValueError(f"Plant {code}: invalid county geometry; relevance unknown")
        possible = set(zones.index[zones.geometry.intersects(geometry)])
        if not possible:
            raise ValueError(f"Plant {code}: county {fips} has no zone coverage; relevance unknown")
        if overlap := possible & needed:
            related.append(f"{code} (county {fips}; zones {', '.join(sorted(overlap))})")
    if related:
        raise ValueError("Unresolved plants may supply the requested county's local/import grids: "
                         + "; ".join(related))
    return []


def local_water(needed, flows, aware, plant_path, cooling_path,
                plant_county_path, counties, zones, allow_unresolved=False, cache=None,
                county_corrections_path=DEFAULT_COUNTY_CORRECTIONS,
                zone_overrides_path=DEFAULT_ZONE_OVERRIDES, cooling_estimates_path=None):
    """Join cooling plants to county CF and exact eGRID balancing-authority code.

    A needed zone with no cooling plants and no thermal or unknown generation in
    Electricity Maps (for example a hydro-only utility) gets zero water. Other
    zones without included plants are left out, so grids depending on them fail.
    cooling_estimates_path optionally supplies estimated consumption for plants
    whose EIA reports are incomplete (see scripts/estimate_cooling_water.py).
    """
    ignored = []
    for zone in needed:
        if zone not in flows:
            raise ValueError(f"{zone}: no source electricity data (including international imports)")
    ba_zones = {}
    for zone in flows:
        code = zone.rsplit("-", 1)[-1]
        if code in ba_zones:
            raise ValueError(f"Ambiguous balancing-authority code: {code}")
        ba_zones[code] = zone
    if cache is not None and "plants" in cache:
        plants = cache["plants"].copy()
        cooling_ids = cache["cooling_ids"]
    else:
        plants = pd.read_excel(plant_path, sheet_name="PLNT23", header=1,
                               usecols=["YEAR", "ORISPL", "FIPSST", "FIPSCNTY", "BACODE"],
                               dtype={"FIPSST": str, "FIPSCNTY": str})
        cooling_ids = set(cooling_records(cooling_path, cache)["Plant Code"])
        if cache is not None:
            cache["plants"] = plants.copy()
            cache["cooling_ids"] = cooling_ids
    if county_corrections_path is not None:
        plants = apply_county_corrections(plants, load_county_corrections(county_corrections_path))
    if zone_overrides_path is not None:
        plants = apply_zone_overrides(plants, load_zone_overrides(zone_overrides_path))
    # Supplement absent plants only with explicit, sourced county/authority data.
    missing = cooling_ids - set(plants.ORISPL)
    if missing:
        mapping = load_plant_counties(plant_county_path)
        unknown = missing - set(mapping.index)
        if unknown and not allow_unresolved:
            raise ValueError(f"Unmapped EIA plant counties: {sorted(unknown)}; relevance unknown")
        ignored.extend(unknown)
        missing -= unknown
        if "balancing_authority" in mapping.columns:
            assigned = mapping.loc[sorted(missing)]
            assigned = assigned[assigned.balancing_authority != ""]
            if not assigned.balancing_authority.isin(ba_zones).all():
                raise ValueError("Explicit plant balancing authority has no matching electricity zone")
            supplements = pd.DataFrame([
                {"YEAR": 2023, "ORISPL": code, "FIPSST": row.county_fips[:2],
                 "FIPSCNTY": row.county_fips[2:], "BACODE": row.balancing_authority}
                for code, row in assigned.iterrows()
            ], columns=plants.columns)
            plants = pd.concat([plants, supplements], ignore_index=True)
            missing -= set(assigned.index)
        ignored.extend(check_unresolved_plants(mapping.loc[sorted(missing), "county_fips"].to_dict(),
                                               needed, counties, zones, allow_unresolved))
    plants = plants[plants.ORISPL.isin(cooling_ids)].copy()
    plants["zone"] = plants.BACODE.map(ba_zones)
    plants["fips"] = plants.FIPSST.str.zfill(2) + plants.FIPSCNTY.str.zfill(3)
    unresolved = plants[plants.zone.isna() & plants.FIPSST.isin(CONUS_STATES.values())]
    ignored.extend(check_unresolved_plants(dict(zip(unresolved.ORISPL, unresolved.fips)),
                                           needed, counties, zones, allow_unresolved))
    plants = plants[plants.zone.isin(needed)].copy()
    zones_with_plants = set(plants.zone)
    if plants.ORISPL.duplicated().any() or not (plants.YEAR == 2023).all():
        raise ValueError("Expected unique 2023 eGRID plant records")
    if not plants.fips.isin(aware.index).all():
        raise ValueError("Cooling plant county missing from AWARE-US; no geographic substitution")
    estimates = load_cooling_estimates(cooling_estimates_path) if cooling_estimates_path is not None else None
    totals = load_cooling(cooling_path, set(plants.ORISPL), allow_unresolved, cache, estimates)
    ignored.extend(set(plants.ORISPL) - set(totals))
    plants = plants[plants.ORISPL.isin(totals)].copy()
    plants["water"] = plants.ORISPL.map(totals)
    plants["weighted_water"] = plants.water * plants.fips.map(aware.annual_cf)
    local = plants.groupby("zone")[["water", "weighted_water"]].sum().to_dict("index")
    for zone, count in plants.groupby("zone").size().items():
        local[zone]["cooling_plants"] = int(count)
    for zone in needed - zones_with_plants:
        if flows[zone].get("possibly_thermal") == 0:
            local[zone] = {"water": 0.0, "weighted_water": 0.0, "cooling_plants": 0}
    methods = sorted(set(plants.fips.map(aware.fill_method)))
    return local, methods, sorted(set(ignored))


def water_range(counties, aware, zones, flows, paths, allow_unresolved, selected_zone, selected_grid,
                cache=None):
    """Find the range among counties for which this model can calculate a value."""
    zone_counties = {}
    excluded = 0
    for _, county in counties.iterrows():
        if county.GEOID not in aware.index:
            excluded += 1
            continue
        try:
            zone = site_zone(county, counties.crs, zones)
        except ValueError:
            excluded += 1
            continue
        zone_counties.setdefault(zone, []).append(county.GEOID)
    values = []
    cache = {} if cache is None else cache
    # A grid factor is shared by its counties; skip grids with incomplete inputs.
    for zone, fips_codes in zone_counties.items():
        try:
            if zone == selected_zone:
                grid_value = selected_grid
            else:
                local, _, _ = local_water(required_zones(zone, flows), flows, aware, paths["plants"],
                                          paths["cooling"], paths["plant_counties"], counties, zones,
                                          allow_unresolved, cache,
                                          paths.get("county_corrections", DEFAULT_COUNTY_CORRECTIONS),
                                          paths.get("plant_zone_overrides", DEFAULT_ZONE_OVERRIDES))
                grid_value = grid_stress(zone, flows, local)["grid_water_stress"]
            values.extend((float(aware.loc[fips, "annual_cf"]) + grid_value) / 2 for fips in fips_codes)
        except (ValueError, KeyError):
            excluded += len(fips_codes)
    if not values:
        raise ValueError("No counties have calculable water stress for normalization")
    return min(values), max(values), len(values), excluded


def main(argv=None):
    """Parse command-line inputs and run the water stress workflow."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("county", help="Five-digit 2020 county FIPS or county name with --state")
    parser.add_argument("--state", help="CONUS state abbreviation")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--counties", type=Path, help="County boundaries matching AWARE-US (2020)")
    parser.add_argument("--plant-counties", type=Path, default=DEFAULT_PLANT_COUNTIES,
                        help="Verified plant-code/county mapping for plants absent from eGRID")
    parser.add_argument("--county-corrections", type=Path, default=DEFAULT_COUNTY_CORRECTIONS,
                        help="Sourced county FIPS for eGRID plants with a blank county code")
    parser.add_argument("--plant-zone-overrides", type=Path, default=DEFAULT_ZONE_OVERRIDES,
                        help="Sourced balancing-authority overrides for eGRID plants")
    parser.add_argument("--json", action="store_true", help="Include components and source provenance")
    parser.add_argument("--allow-unresolved", type=str.lower, choices=["true", "false"], default="false",
                        help="Skip unresolved plants or plants missing cooling consumption (default: false)")
    args = parser.parse_args(argv)
    allow_unresolved = args.allow_unresolved == "true"
    paths = {
        "aware": args.data_dir / "processed/aware_us_county_filled.csv",
        "cooling": args.data_dir / "raw/eia_cooling_water/Cooling_Boiler_Generator_Data_Summary_2023.xlsx",
        "plants": args.data_dir / "raw/egrid/egrid2023_data_rev2.xlsx",
        "power": args.data_dir / "raw/electricitymaps/power_breakdown_2023_yearly.json",
        "zones": args.data_dir / "raw/zones/geo.generated.json",
        "counties": args.counties or args.data_dir / "raw/counties/cb_2020_us_county_500k.zip",
        "plant_counties": args.plant_counties,
        "county_corrections": args.county_corrections,
        "plant_zone_overrides": args.plant_zone_overrides,
    }
    try:
        aware = load_aware(paths["aware"])
        counties = load_counties(paths["counties"])
        county = select_county(counties, args.county, args.state)
        if county.GEOID not in aware.index:
            raise ValueError(f"County {county.GEOID} is missing from AWARE-US; use 2020 boundaries")
        site = aware.loc[county.GEOID]
        zones = load_zones(paths["zones"])
        zone = site_zone(county, counties.crs, zones)
        flows = load_flows(paths["power"])
        if zone not in flows:
            raise ValueError(f"{zone}: missing annual electricity data")
        cache = {}
        local, methods, ignored = local_water(required_zones(zone, flows), flows, aware, paths["plants"],
                                             paths["cooling"], paths["plant_counties"], counties, zones,
                                             allow_unresolved, cache, paths["county_corrections"],
                                             paths["plant_zone_overrides"])
        if ignored:
            print(f"warning: ignoring unresolved plants {ignored}; their water consumption is excluded",
                  file=sys.stderr)
        grid = grid_stress(zone, flows, local)
        if grid["excluded_international_imports"]:
            print(f"warning: excluding international imports {grid['excluded_international_imports']} "
                  f"({grid['excluded_international_import_share']:.1%} of supply) without US water data",
                  file=sys.stderr)
        minimum, maximum, included, excluded = water_range(
            counties, aware, zones, flows, paths, allow_unresolved, zone, grid["grid_water_stress"], cache)
        raw_score = (float(site.annual_cf) + grid["grid_water_stress"]) / 2
        result = {"normalized_score": suitability(raw_score, minimum, maximum),
                  "normalization": {"minimum": minimum, "maximum": maximum,
                                    "included_counties": included, "excluded_counties": excluded},
                  "county_fips": county.GEOID, "county_name": county.NAMELSAD,
                  "state": site.STUSPS, "year": 2023, "zone": zone,
                  "water_stress": raw_score,
                  "site_water_stress": float(site.annual_cf), **grid,
                  "site_weight": 0.5, "grid_weight": 0.5, "unit": "AWARE-US factor",
                  "allow_unresolved": allow_unresolved, "ignored_unresolved_plant_codes": ignored,
                  "plant_zone_assignment": "eGRID or explicit mapped balancing authority matched to zone code suffix",
                  "export_allocation": "proportional across local production and direct imports",
                  "international_imports": "excluded: no AWARE-US, eGRID or EIA cooling data",
                  "zero_cooling_zones": "US zones with no cooling plants and no thermal or unknown "
                                        "Electricity Maps generation contribute zero water",
                  "site_fill_method": site.fill_method, "grid_fill_methods": methods,
                  "sources": {key: str(path.resolve()) for key, path in paths.items()}}
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(2, f"error: {error}\n")
    if site.fill_method != "aware_us" or any(method != "aware_us" for method in methods):
        print("warning: using previously filled AWARE-US county factors; see --json for fill methods", file=sys.stderr)
    print(json.dumps(result, indent=2, allow_nan=False) if args.json else f"{result['normalized_score']:g}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
