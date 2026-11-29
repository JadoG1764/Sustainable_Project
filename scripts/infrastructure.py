"""Score a CONUS county's proximity to confirmed in-service transmission lines.

Uses the projected county centroid (interior point if necessary), not the nearest
county boundary. Voltage is a screening proxy, not available electrical capacity.
"""

import argparse
import json
import math
from pathlib import Path
import sys

import geopandas as gpd
from shapely.geometry import shape

from normalization import suitability
from county_resolution import ALBERS, DEFAULT_DATA_DIR, load_counties, select_county


DESIGN_LOAD_MW = 100.0
# Explicit screening assumptions, not conductor ratings present in the source.
DESIGN_CURRENT_A = 600.0
DESIGN_POWER_FACTOR = 0.95
CALCULATED_MIN_VOLTAGE_KV = DESIGN_LOAD_MW * 1000 / (
    math.sqrt(3) * DESIGN_CURRENT_A * DESIGN_POWER_FACTOR
)
# Round 101.29 kV up to the next common US nominal transmission voltage.
DEFAULT_MIN_VOLTAGE_KV = 115.0
DEFAULT_MAX_DISTANCE_KM = 50.0


def positive_number(value, label):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value <= 0):
        raise ValueError(f'{label} must be finite and positive')


def load_transmission(pages_dir, min_voltage_kv=DEFAULT_MIN_VOLTAGE_KV):
    """Read all local WGS84 pages; return qualifying linework in EPSG:5070."""
    positive_number(min_voltage_kv, 'Minimum voltage')
    pages_dir = Path(pages_dir)
    if not pages_dir.is_dir():
        raise FileNotFoundError(f'Transmission pages directory not found: {pages_dir}')
    paths = sorted(pages_dir.glob('lines_*.geojson'))
    if not paths:
        raise ValueError('No transmission pages found')
    features, seen = [], set()
    required = {'OBJECTID_1', 'VOLTAGE', 'VOLT_CLASS', 'TYPE', 'STATUS'}
    for path in paths:
        with path.open(encoding='utf-8') as handle:
            page = json.load(handle)
        if (not isinstance(page, dict) or page.get('type') != 'FeatureCollection'
                or not isinstance(page.get('features'), list)):
            raise ValueError(f'{path.name}: expected a GeoJSON FeatureCollection')
        # GeoJSON without a CRS uses WGS84 by definition. Never use the service
        # metadata CRS (3857) for these exported WGS84 pages.
        crs = page.get('crs')
        if crs is not None and crs not in (
            {'type': 'name', 'properties': {'name': 'EPSG:4326'}},
            {'type': 'name', 'properties': {'name': 'urn:ogc:def:crs:OGC:1.3:CRS84'}},
        ):
            raise ValueError(f'{path.name}: transmission pages must use WGS84')
        for feature in page['features']:
            if not isinstance(feature, dict) or feature.get('type') != 'Feature':
                raise ValueError(f'{path.name}: invalid feature')
            attrs = feature.get('properties')
            if not isinstance(attrs, dict) or not required.issubset(attrs):
                raise ValueError(f'{path.name}: missing transmission fields')
            identifier = attrs['OBJECTID_1']
            if isinstance(identifier, bool) or not isinstance(identifier, int):
                raise ValueError(f'{path.name}: invalid OBJECTID_1')
            if identifier in seen:
                raise ValueError(f'Duplicate transmission OBJECTID_1: {identifier}')
            seen.add(identifier)
            voltage = attrs['VOLTAGE']
            if (attrs['STATUS'] != 'IN SERVICE'
                    or not isinstance(attrs['TYPE'], str)
                    or not isinstance(attrs['VOLT_CLASS'], str)
                    or 'DC' in attrs['TYPE'].upper()
                    or 'DC' in attrs['VOLT_CLASS'].upper()
                    or isinstance(voltage, bool) or not isinstance(voltage, (int, float))
                    or not math.isfinite(voltage) or voltage <= 0
                    or voltage < min_voltage_kv):
                continue
            try:
                geometry = shape(feature['geometry'])
            except (KeyError, TypeError, AttributeError, ValueError) as exc:
                raise ValueError(f'{identifier}: invalid transmission geometry') from exc
            if (geometry.geom_type not in ('LineString', 'MultiLineString')
                    or geometry.is_empty or not geometry.is_valid):
                raise ValueError(f'{identifier}: expected nonempty valid transmission linework')
            if not (-180 <= geometry.bounds[0] <= geometry.bounds[2] <= 180
                    and -90 <= geometry.bounds[1] <= geometry.bounds[3] <= 90):
                raise ValueError(f'{identifier}: coordinates outside WGS84 bounds')
            features.append({'geometry': geometry, 'OBJECTID_1': identifier,
                             'VOLTAGE': float(voltage)})
    if not features:
        raise ValueError('No qualifying IN SERVICE, non-DC lines with known voltage')
    return gpd.GeoDataFrame(features, crs=4326).to_crs(ALBERS)


def county_infrastructure(county, county_crs, lines,
                          max_distance_km=DEFAULT_MAX_DISTANCE_KM):
    """Return linear-decay score and provenance from prefiltered metric linework."""
    positive_number(max_distance_km, 'Maximum distance')
    if lines.empty or lines.crs is None or lines.crs.to_epsg() != ALBERS:
        raise ValueError('Transmission lines must be nonempty and projected to EPSG:5070')
    source_geometry = county.geometry
    if (county_crs is None or source_geometry is None or source_geometry.is_empty
            or not source_geometry.is_valid
            or source_geometry.geom_type not in ('Polygon', 'MultiPolygon')):
        raise ValueError('County must have a CRS and a nonempty valid polygon')
    geometry = gpd.GeoSeries([source_geometry], crs=county_crs).to_crs(ALBERS).iloc[0]
    point = geometry.centroid
    point_method = 'centroid'
    if not geometry.covers(point):
        point = geometry.representative_point()
        point_method = 'interior_point'
    # Segment distance, not distance to vertices, endpoints, or the county edge.
    distances = lines.geometry.distance(point)
    if not all(math.isfinite(value) and value >= 0 for value in distances):
        raise ValueError('Transmission distances must be finite and nonnegative')
    distance_m = float(distances.min())
    nearest = lines[distances == distance_m].sort_values('OBJECTID_1').iloc[0]
    distance_km = distance_m / 1000
    lonlat = gpd.GeoSeries([point], crs=ALBERS).to_crs(4326).iloc[0]
    return {
        'county_fips': county['GEOID'], 'county_name': county['NAMELSAD'],
        'infrastructure_score': float(max(0.0, min(1.0, 1 - distance_km / max_distance_km))),
        'distance_to_line_km': distance_km, 'max_distance_km': float(max_distance_km),
        'nearest_line_id': int(nearest['OBJECTID_1']),
        'nearest_line_voltage_kv': float(nearest['VOLTAGE']),
        'qualifying_line_count': len(lines), 'point_method': point_method,
        'lookup_point': {'latitude': lonlat.y, 'longitude': lonlat.x},
        'distance_crs': 'EPSG:5070', 'required_status': 'IN SERVICE',
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('county', help='Five-digit CONUS county FIPS, or name with --state')
    parser.add_argument('--state', help='Two-letter CONUS state abbreviation, e.g. UT')
    parser.add_argument('--data-dir', type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument('--counties', type=Path, help='County boundaries; defaults to Census 2023 ZIP')
    parser.add_argument('--json', action='store_true', help='Include distances and source provenance')
    parser.add_argument('--min-voltage-kv', type=float, default=DEFAULT_MIN_VOLTAGE_KV,
                        help='Minimum qualifying line voltage in kV (default: 115)')
    parser.add_argument('--max-distance-km', type=float, default=DEFAULT_MAX_DISTANCE_KM,
                        help='Distance where the score reaches zero in km (default: 50)')
    parser.add_argument("--allow-unresolved", type=str.lower, choices=["true", "false"],
                        default="false", help="Compatibility option; this metric has no unresolved-plant handling")
    args = parser.parse_args(argv)
    county_path = args.counties or args.data_dir / 'raw/counties/cb_2023_us_county_500k.zip'
    pages_dir = args.data_dir / 'raw/transmission/pages'
    try:
        positive_number(args.min_voltage_kv, 'Minimum voltage')
        positive_number(args.max_distance_km, 'Maximum distance')
        counties = load_counties(county_path)
        county = select_county(counties, args.county, args.state)
        lines = load_transmission(pages_dir, args.min_voltage_kv)
        result = county_infrastructure(county, counties.crs, lines, args.max_distance_km)
        projected = counties.to_crs(ALBERS)
        points = projected.geometry.centroid
        points = points.where(projected.geometry.covers(points), projected.geometry.representative_point())
        _, distances = lines.sindex.nearest(points, return_distance=True)
        scores = [max(0.0, 1 - float(distance) / (args.max_distance_km * 1000))
                  for distance in distances]
        minimum, maximum = min(scores), max(scores)
        raw = result['infrastructure_score']
        result['normalized_score'] = 1.0 if minimum == maximum else 1 - suitability(raw, minimum, maximum)
        result['normalization'] = {'minimum': minimum, 'maximum': maximum,
                                   'scope': 'all loaded CONUS counties'}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(2, f'error: {exc}\n')
    result['min_voltage_kv'] = args.min_voltage_kv
    result['sources'] = {'transmission_pages': str(pages_dir.resolve()),
                         'county_boundaries': str(county_path.resolve())}
    if args.json:
        print(json.dumps(result, indent=2, allow_nan=False))
    else:
        print(str(result['normalized_score']))
    return 0


if __name__ == '__main__':
    sys.exit(main())
