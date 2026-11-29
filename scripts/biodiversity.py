"""Look up a CONUS county's electricity-related FABRIC biodiversity suitability.

The county inherits an eGRID subregion at its projected centroid (an interior
point if necessary). OBI represents one 100 MW facility-year at 70% load.
"""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import sys

import geopandas as gpd
from shapely import make_valid

from county_resolution import ALBERS, CONUS_STATES, DEFAULT_DATA_DIR, load_counties, select_county
from normalization import suitability
from prepare_fabric_inputs import CONUS_SUBREGIONS


def load_boundaries(path, multiple=False):
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f'eGRID boundary file not found: {path}')
    source = f'zip://{path}' if path.suffix.lower() == '.zip' else str(path)
    frame = gpd.read_file(source)
    if frame.crs is None or frame.empty:
        raise ValueError('eGRID boundaries need a CRS and at least one feature')
    if not multiple:
        if 'Subregion' not in frame:
            raise ValueError('Expected EPA subregion boundaries with Subregion field')
        frame = frame[frame.Subregion.isin(CONUS_SUBREGIONS)].copy()
    if (frame.geometry.isna().any() or frame.geometry.is_empty.any()
            or not frame.geometry.geom_type.isin(['Polygon', 'MultiPolygon']).all()):
        raise ValueError('eGRID boundaries contain missing, empty or non-polygon geometry')
    repaired = int((~frame.geometry.is_valid).sum())
    if repaired:
        # EPA's official representational polygons contain self-intersections.
        # Preserve polygon structure, discarding collapsed non-area remnants.
        invalid = ~frame.geometry.is_valid
        frame.loc[invalid, 'geometry'] = frame.loc[invalid, 'geometry'].map(
            lambda geometry: make_valid(geometry, method='structure', keep_collapsed=False))
        if (frame.geometry.is_empty.any() or not frame.geometry.is_valid.all()
                or not frame.geometry.geom_type.isin(['Polygon', 'MultiPolygon']).all()):
            raise ValueError('eGRID boundary topology could not be repaired as polygons')
    frame.attrs['geometry_repairs'] = repaired
    if multiple:
        if 'MultipleSu' not in frame:
            raise ValueError('Expected EPA Multiple Subregions boundaries with MultipleSu field')
        return frame.to_crs(ALBERS)
    if set(frame.Subregion) != CONUS_SUBREGIONS:
        raise ValueError('Boundaries must contain all 22 CONUS eGRID subregions')
    frame = frame.dissolve(by='Subregion').to_crs(ALBERS)
    frame['area_m2'] = frame.geometry.area
    frame.attrs['geometry_repairs'] = repaired
    return frame


def load_biodiversity(path):
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError('Subregion biodiversity results are missing. Run prepare_fabric_inputs.py '
                                'and run_fabric_obi.py first.')
    metadata = json.loads(path.with_suffix('.metadata.json').read_text())
    if metadata.get('output_sha256') != hashlib.sha256(path.read_bytes()).hexdigest():
        raise ValueError('Biodiversity metadata does not match the CSV; rebuild the results')
    if metadata.get('year') != 2023 or metadata.get('geography') != '22 CONUS eGRID subregions':
        raise ValueError('Expected 2023 FABRIC results for all 22 CONUS eGRID subregions')
    values = {}
    scores = {}
    with path.open(newline='', encoding='utf-8') as handle:
        for row in csv.DictReader(handle):
            code = row['subregion']
            value = float(row['OBI'])
            if code not in CONUS_SUBREGIONS or code in values:
                raise ValueError(f'{code}: unexpected or duplicate subregion')
            if not math.isfinite(value) or value < 0:
                raise ValueError(f'{code}: OBI must be finite and nonnegative')
            values[code] = value
            scores[code] = float(row['normalized_score'])
    if values.keys() != CONUS_SUBREGIONS:
        raise ValueError('Biodiversity results must include all 22 CONUS subregions')
    minimum, maximum = min(values.values()), max(values.values())
    for code in values:
        if not math.isclose(scores[code], suitability(values[code], minimum, maximum), abs_tol=1e-12):
            raise ValueError(f'{code}: inconsistent normalized score')
    bounds = metadata['normalization']
    if bounds['minimum'] != minimum or bounds['maximum'] != maximum:
        raise ValueError('Biodiversity normalization metadata does not match the CSV')
    if not isinstance(metadata.get('source_caveats'), list):
        raise ValueError('Biodiversity results lack source caveats')
    coverage = metadata.get('preparation', {}).get('nh3_coverage', {})
    if set(coverage) != CONUS_SUBREGIONS:
        raise ValueError('Biodiversity results lack complete NH3 coverage metadata')
    for code, row in coverage.items():
        if not isinstance(row.get('unresolved_plants'), list) or not isinstance(row.get('proxy_plants'), int):
            raise ValueError(f'{code}: invalid NH3 coverage metadata')
    return values, metadata


def county_biodiversity(county, county_crs, subregions, multiple, values,
                        max_distance_km=50.0, subregion_override=None):
    if not math.isfinite(max_distance_km) or max_distance_km < 0:
        raise ValueError('Maximum distance must be finite and nonnegative')
    for frame in (subregions, multiple):
        if frame.crs is None or frame.crs.to_epsg() != ALBERS or frame.empty:
            raise ValueError('eGRID boundaries must be nonempty and projected to EPSG:5070')
    geometry = county.geometry
    if county_crs is None or geometry is None or geometry.is_empty or not geometry.is_valid:
        raise ValueError('County geometry must be valid and have a CRS')
    geometry = gpd.GeoSeries([geometry], crs=county_crs).to_crs(ALBERS).iloc[0]
    point = geometry.centroid
    point_method = 'centroid'
    if not geometry.covers(point):
        point = geometry.representative_point()
        point_method = 'interior_point'
    candidates = subregions[subregions.geometry.covers(point)]
    method, distance = 'point_in_subregion', 0.0
    if candidates.empty:
        distances = subregions.geometry.distance(point)
        distance = float(distances.min()) / 1000
        if distance > max_distance_km:
            raise ValueError(f"{county['GEOID']}: nearest eGRID subregion is {distance:.2f} km away; "
                             f'exceeds {max_distance_km:g} km limit')
        candidates = subregions[(distances - distances.min()).abs() <= 1e-6]
        method = 'nearest_subregion'
    primary = candidates.assign(code=candidates.index).sort_values(['area_m2', 'code']).index[0]
    code = subregion_override or primary
    if code not in CONUS_SUBREGIONS or code not in values:
        raise ValueError(f'{code}: no CONUS subregion biodiversity value; refusing to substitute')
    minimum, maximum = min(values.values()), max(values.values())
    lonlat = gpd.GeoSeries([point], crs=ALBERS).to_crs(4326).iloc[0]
    return {
        'county_fips': county['GEOID'], 'county_name': county['NAMELSAD'],
        'state': next(k for k, v in CONUS_STATES.items() if v == county['STATEFP']),
        'year': 2023, 'subregion': code, 'primary_subregion': primary,
        'subregion_override': subregion_override,
        'OBI': values[code], 'unit': 'species·yr per facility operating year',
        'normalized_score': suitability(values[code], minimum, maximum),
        'normalization': {'minimum': minimum, 'maximum': maximum,
                          'scope': '22 CONUS eGRID subregions', 'direction': 'higher is better'},
        'mapping_method': 'explicit_subregion_override' if subregion_override else method,
        'point_method': point_method, 'distance_to_subregion_km': distance,
        'candidate_subregions': sorted(candidates.index),
        'possible_multiple_subregions': bool(multiple.geometry.covers(point).any()),
        'lookup_point': {'latitude': lonlat.y, 'longitude': lonlat.x},
        'rate_basis': 'generation; imports and line losses are not modeled',
        'boundary_geometry_repairs': {
            'primary': subregions.attrs.get('geometry_repairs', 0),
            'multiple': multiple.attrs.get('geometry_repairs', 0)},
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('county', help='Five-digit CONUS county FIPS, or name with --state')
    parser.add_argument('--state', help='Two-letter CONUS state abbreviation')
    parser.add_argument('--data-dir', type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument('--counties', type=Path, help='Census county boundaries; defaults to 2023 ZIP')
    parser.add_argument('--input', type=Path, help='Prepared subregion biodiversity CSV with metadata')
    parser.add_argument('--subregions', type=Path, help='EPA primary subregion boundary ZIP')
    parser.add_argument('--multiple-subregions', type=Path, help='EPA multiple-subregion boundary ZIP')
    parser.add_argument('--subregion', choices=sorted(CONUS_SUBREGIONS),
                        help='Explicit supplying subregion override, e.g. after checking the utility')
    parser.add_argument('--max-distance-km', type=float, default=50.0,
                        help='Maximum nearest-subregion fallback (default 50; 0 requires containment)')
    parser.add_argument('--json', action='store_true', help='Include raw OBI, sources and mapping details')
    parser.add_argument("--allow-unresolved", type=str.lower, choices=["true", "false"],
                        default="false", help="Compatibility option; this metric has no unresolved-plant handling")
    args = parser.parse_args(argv)
    paths = {
        'biodiversity': args.input or args.data_dir / 'processed/fabric_subregion_biodiversity.csv',
        'county_boundaries': args.counties or args.data_dir / 'raw/counties/cb_2023_us_county_500k.zip',
        'subregion_boundaries': args.subregions or args.data_dir / 'raw/egrid/egrid2023_subregions.zip',
        'multiple_subregion_boundaries': args.multiple_subregions or args.data_dir / 'raw/egrid/egrid2023_multiple_subregions.zip',
    }
    try:
        values, metadata = load_biodiversity(paths['biodiversity'])
        counties = load_counties(paths['county_boundaries'])
        county = select_county(counties, args.county, args.state)
        result = county_biodiversity(
            county, counties.crs, load_boundaries(paths['subregion_boundaries']),
            load_boundaries(paths['multiple_subregion_boundaries'], multiple=True), values,
            args.max_distance_km, args.subregion,
        )
        # Reject stale results after a new preparation attempt exposes data gaps.
        audit_path = paths['biodiversity'].parent / 'fabric_nh3_plant_audit.csv'
        expected = metadata.get('preparation', {}).get('plant_audit_sha256')
        if expected != hashlib.sha256(audit_path.read_bytes()).hexdigest():
            raise ValueError('NH3 audit changed; rebuild subregion inputs and biodiversity results')
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(2, f'error: {error}\n')
    result['sources'] = {key: str(path.resolve()) for key, path in paths.items()}
    result['source_caveats'] = metadata['source_caveats']
    result['nh3_coverage'] = metadata['preparation']['nh3_coverage'][result['subregion']]
    if result['mapping_method'] == 'nearest_subregion':
        print('warning: using a nearby eGRID subregion outside its boundary; '
              'this may not identify the supplying grid.', file=sys.stderr)
    if result['possible_multiple_subregions'] or len(result['candidate_subregions']) > 1:
        print('warning: multiple eGRID subregions may supply this location; '
              'check the utility and use --subregion if known. See --json.', file=sys.stderr)
    if result['nh3_coverage']['unresolved_plants']:
        print('warning: unresolved plant NH3 is assumed zero; this may underestimate OBI. See --json.', file=sys.stderr)
    if result['nh3_coverage']['proxy_plants']:
        print('warning: selected subregion includes draft 2021 NH3 plant-rate fallbacks; '
              'see --json and the plant audit.', file=sys.stderr)
    if args.json:
        print(json.dumps(result, indent=2, allow_nan=False))
    else:
        print(f"{result['normalized_score']:g}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
