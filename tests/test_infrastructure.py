"""Infrastructure contract tests using synthetic counties and line pages only."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest

import geopandas as gpd
from shapely.geometry import LineString, MultiLineString, Point, box, mapping

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import infrastructure as infra


def feature(identifier=1, voltage=115, status='IN SERVICE', line_type='AC; OVERHEAD',
            voltage_class='100-161', geometry=None):
    return {'type': 'Feature', 'properties': {
        'OBJECTID_1': identifier, 'VOLTAGE': voltage, 'STATUS': status,
        'TYPE': line_type, 'VOLT_CLASS': voltage_class,
    }, 'geometry': mapping(geometry if geometry is not None else
                           LineString([(-112, 40), (-111, 41)]))}


class InfrastructureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)
        self.pages = self.data / 'raw/transmission/pages'
        self.pages.mkdir(parents=True)
        self.counties = gpd.GeoDataFrame({
            'STATEFP': ['49', '24', '24'], 'GEOID': ['49035', '24005', '24510'],
            'NAME': ['Salt Lake', 'Baltimore', 'Baltimore'],
            'NAMELSAD': ['Salt Lake County', 'Baltimore County', 'Baltimore city'],
        }, geometry=[box(-100, -100, 100, 100)] * 3, crs=5070)
        self.county_path = self.data / 'counties.geojson'
        self.counties.to_file(self.county_path, driver='GeoJSON')

    def write_page(self, rows, name='lines_00000.geojson', **overrides):
        payload = {'type': 'FeatureCollection', 'features': rows,
                   'crs': {'type': 'name', 'properties': {'name': 'EPSG:4326'}}}
        payload.update(overrides)
        (self.pages / name).write_text(json.dumps(payload))

    def lines(self, distances=(25000,)):
        return gpd.GeoDataFrame({'OBJECTID_1': list(range(len(distances))),
                                 'VOLTAGE': [115.0] * len(distances)},
                                geometry=[LineString([(d, -1000), (d, 1000)])
                                          for d in distances], crs=5070)

    def lookup(self, lines=None, **kwargs):
        return infra.county_infrastructure(self.counties.iloc[0], self.counties.crs,
                                            self.lines() if lines is None else lines, **kwargs)

    def cli(self, *args):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            result = infra.main(['49035', '--data-dir', str(self.data),
                                 '--counties', str(self.county_path), *args])
        return result, out.getvalue(), err.getvalue()

    def test_default_voltage_calculation(self):
        self.assertAlmostEqual(infra.DESIGN_LOAD_MW, 100)
        calculated = 100 * 1000 / (math.sqrt(3) * 600 * .95)
        self.assertAlmostEqual(infra.CALCULATED_MIN_VOLTAGE_KV, calculated)
        self.assertLess(calculated, 115)
        self.assertEqual(infra.DEFAULT_MIN_VOLTAGE_KV, 115)
        self.assertEqual(infra.DEFAULT_MAX_DISTANCE_KM, 50)

    def test_pages_combined_inclusive_threshold_and_multilines(self):
        self.write_page([feature(1, 115), feature(2, 114)])
        self.write_page([feature(3, 230, geometry=MultiLineString([
            [(-110, 40), (-110, 41)], [(-109, 40), (-109, 41)]]))],
            name='lines_02000.geojson')
        lines = infra.load_transmission(self.pages)
        self.assertEqual(set(lines.OBJECTID_1), {1, 3})
        self.assertEqual(lines.crs.to_epsg(), 5070)
        self.assertTrue(lines.geometry.is_valid.all())
        self.assertEqual(list(infra.load_transmission(self.pages, 230).OBJECTID_1), [3])

    def test_only_confirmed_in_service_non_dc_known_voltage(self):
        rows = [feature(1)]
        for i, status in enumerate(['NOT AVAILABLE', 'INACTIVE', 'UNDER CONSTRUCTION',
                                    'PROPOSED', None, 'in service'], start=2):
            rows.append(feature(i, status=status))
        rows += [feature(10, voltage_class='DC'), feature(11, line_type='DC; OVERHEAD')]
        for i, value in enumerate([None, -999999, 0, True, 'UNKNOWN', float('nan'),
                                    float('inf')], start=20):
            rows.append(feature(i, voltage=value))
        self.write_page(rows)
        self.assertEqual(list(infra.load_transmission(self.pages).OBJECTID_1), [1])

    def test_missing_class_or_type_cannot_silently_admit_dc(self):
        for key in ['VOLT_CLASS', 'TYPE', 'STATUS', 'VOLTAGE', 'OBJECTID_1']:
            row = feature()
            del row['properties'][key]
            self.write_page([row])
            with self.subTest(key=key), self.assertRaises(ValueError):
                infra.load_transmission(self.pages)

    def test_empty_missing_and_no_qualifying_lines_fail(self):
        with self.assertRaises(FileNotFoundError):
            infra.load_transmission(self.data / 'missing')
        with self.assertRaises(ValueError):
            infra.load_transmission(self.pages)
        for rows in [[], [feature(voltage=100)], [feature(status='NOT AVAILABLE')]]:
            self.write_page(rows)
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                infra.load_transmission(self.pages)

    def test_duplicate_ids_and_wrong_collection_or_crs_fail(self):
        for rows, overrides in [([feature(), feature()], {}),
                                ([feature()], {'type': 'Feature'}),
                                ([feature()], {'features': None}),
                                ([feature()], {'crs': {'type': 'name',
                                   'properties': {'name': 'EPSG:3857'}}})]:
            self.write_page(rows, **overrides)
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                infra.load_transmission(self.pages)

    def test_bad_qualifying_geometries_fail(self):
        for geometry in [None, mapping(Point(-112, 40)), mapping(LineString()),
                         {'type': 'LineString', 'coordinates': [[-112, 40], [-112, 40]]}]:
            row = feature()
            row['geometry'] = geometry
            self.write_page([row])
            with self.subTest(geometry=geometry), self.assertRaises(ValueError):
                infra.load_transmission(self.pages)

    def test_exact_linear_decay_boundaries_and_nearest_segment(self):
        for metres, score in [(0, 1), (1000, .98), (25000, .5), (50000, 0), (75000, 0)]:
            with self.subTest(metres=metres):
                result = self.lookup(self.lines((metres, metres + 10000)))
                self.assertIsInstance(result['infrastructure_score'], float)
                self.assertAlmostEqual(result['infrastructure_score'], score)
                self.assertAlmostEqual(result['distance_to_line_km'], metres / 1000)
                self.assertEqual(result['nearest_line_id'], 0)
                self.assertEqual(result['county_fips'], '49035')
                self.assertEqual(result['point_method'], 'centroid')
        self.assertAlmostEqual(self.lookup(max_distance_km=100)['infrastructure_score'], .75)

    def test_centroid_outside_county_uses_interior_point(self):
        self.counties.loc[0, 'geometry'] = box(-100, -100, 100, 100).difference(box(-90, -90, 90, 90))
        self.assertEqual(self.lookup()['point_method'], 'interior_point')

    def test_distance_is_from_reference_point_not_county_boundary(self):
        self.counties.loc[0, 'geometry'] = box(-30000, -30000, 30000, 30000)
        self.assertAlmostEqual(self.lookup()['distance_to_line_km'], 25)

    def test_reprojects_county_and_rejects_bad_geometry_or_line_crs(self):
        county = self.counties.to_crs(4326).iloc[0]
        result = infra.county_infrastructure(county, 4326, self.lines())
        self.assertAlmostEqual(result['infrastructure_score'], .5, places=5)
        for geometry in [None, Point(), LineString([(0, 0), (1, 1)])]:
            county = self.counties.iloc[0].copy()
            county.geometry = geometry
            with self.subTest(geometry=geometry), self.assertRaises(ValueError):
                infra.county_infrastructure(county, 5070, self.lines())
        for lines in [self.lines().to_crs(4326), self.lines().iloc[:0]]:
            with self.assertRaises(ValueError):
                self.lookup(lines)

    def test_invalid_numeric_parameters_fail(self):
        for value in [0, -1, float('nan'), float('inf'), True]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.lookup(max_distance_km=value)
            with self.subTest(value=value), self.assertRaises(ValueError):
                infra.load_transmission(self.pages, min_voltage_kv=value)

    def test_county_selection_fips_names_and_equivalents(self):
        for county, state in [('49035', None), ('Salt Lake', 'ut'), ('Salt Lake County', 'UT')]:
            self.assertEqual(infra.select_county(self.counties, county, state)['GEOID'], '49035')
        self.assertEqual(infra.select_county(self.counties, 'Baltimore city', 'MD')['GEOID'], '24510')
        for county, state in [('4903', None), ('02013', None), ('15001', None),
                              ('72001', None), ('99999', None), ('Salt Lake', None),
                              ('49035', 'CA'), ('Baltimore', 'MD')]:
            with self.subTest(county=county), self.assertRaises(ValueError):
                infra.select_county(self.counties, county, state)

    def test_cli_float_json_and_name_equivalence(self):
        self.write_page([feature()])
        code, out, err = self.cli()
        self.assertEqual(code, 0)
        self.assertEqual(err, '')
        self.assertTrue(0 <= float(out) <= 1)
        self.assertIn('.', out)
        _, detailed, _ = self.cli('--json')
        result = json.loads(detailed)
        self.assertEqual(float(out), result['normalized_score'])
        self.assertEqual(result['min_voltage_kv'], 115)
        self.assertEqual(result['max_distance_km'], 50)
        self.assertIn('sources', result)
        out2 = StringIO()
        with redirect_stdout(out2):
            infra.main(['Salt Lake', '--state', 'UT', '--data-dir', str(self.data),
                        '--counties', str(self.county_path)])
        self.assertEqual(out, out2.getvalue())

    def test_cli_errors_exit_two_without_score(self):
        for args in [(), ('--min-voltage-kv', 'nan'), ('--max-distance-km', '0')]:
            out, err = StringIO(), StringIO()
            with redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit) as exc:
                infra.main(['49035', '--data-dir', str(self.data),
                            '--counties', str(self.county_path), *args])
            self.assertEqual(exc.exception.code, 2)
            self.assertEqual(out.getvalue(), '')
            self.assertIn('error:', err.getvalue())

    def test_cli_rejects_invalid_flags_with_valid_source_data(self):
        self.write_page([feature()])
        for flag in ['--min-voltage-kv', '--max-distance-km']:
            for value in ['0', '-1', 'nan', 'inf', 'not-a-number']:
                with self.subTest(flag=flag, value=value):
                    out, err = StringIO(), StringIO()
                    with redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit) as exc:
                        infra.main(['49035', '--data-dir', str(self.data),
                                    '--counties', str(self.county_path), f'{flag}={value}'])
                    self.assertEqual(exc.exception.code, 2)
                    self.assertEqual(out.getvalue(), '')
                    self.assertIn('error:', err.getvalue())

    def test_ties_use_smallest_id_regardless_of_row_order(self):
        lines = self.lines((25000, -25000))
        lines['OBJECTID_1'] = [20, 10]
        for ordered in [lines, lines.iloc[::-1]]:
            result = self.lookup(ordered)
            self.assertEqual(result['nearest_line_id'], 10)
            self.assertEqual(result['distance_to_line_km'], 25)

    def test_multipart_distance_uses_nearest_part(self):
        lines = self.lines()
        lines.loc[0, 'geometry'] = MultiLineString([
            [(40000, -100), (40000, 100)], [(10000, -100), (10000, 100)]])
        self.assertAlmostEqual(self.lookup(lines)['infrastructure_score'], .8)

    def test_duplicate_ids_across_pages_and_malformed_json_fail(self):
        self.write_page([feature()])
        self.write_page([feature()], name='lines_02000.geojson')
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            infra.load_transmission(self.pages)
        (self.pages / 'lines_02000.geojson').write_text('{bad json')
        with self.assertRaises(ValueError):
            infra.load_transmission(self.pages)

    def test_cli_overrides_change_filter_and_distance_scale(self):
        # Put a line 25 km east of the reference point, then save as WGS84.
        geometry = self.lines().to_crs(4326).geometry.iloc[0]
        self.write_page([feature(1, 115, geometry=geometry),
                         feature(2, 230, geometry=geometry)])
        _, out, _ = self.cli('--max-distance-km', '100', '--json')
        self.assertAlmostEqual(json.loads(out)['infrastructure_score'], .75, places=6)
        _, out, _ = self.cli('--min-voltage-kv', '230', '--json')
        result = json.loads(out)
        self.assertEqual(result['nearest_line_id'], 2)
        self.assertEqual(result['qualifying_line_count'], 1)
        self.assertEqual(result['min_voltage_kv'], 230)
        self.assertAlmostEqual(result['infrastructure_score'], .5, places=6)
        self.write_page([feature(1, 115)])
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as exc:
            self.cli('--min-voltage-kv', '500')
        self.assertEqual(exc.exception.code, 2)


if __name__ == '__main__':
    unittest.main()
